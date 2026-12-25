"""审核发布 Agent 中的专项检查环节：内容规范、敏感信息与格式检查。

判定完全由规则驱动，结果（PASSED / WARNING / BLOCKED）由代码根据问题严重级别
推导，不依赖模型输出，保证同样稿件得到同样的结论。
"""

from __future__ import annotations

import logging
import re

from app.agents.base import BaseAgent
from app.agents.contracts import SpecialCheckInput, SpecialCheckOutput
from app.agents.runtime import failure_for
from app.core.rules import SpecialCheckRules, load_special_check_rules
from app.schemas.domain import SpecialCheckFinding, SpecialCheckIssue
from app.schemas.enums import AgentName, SpecialCheckResult, SpecialCheckSeverity

logger = logging.getLogger(__name__)

_SOURCE_HINT = ("来源", "资料来源", "参考", "转引自", "http://", "https://")
# "据"单独出现几乎命中任何中文文本，必须要求后接报道类动词才算来源说明。
_SOURCE_PATTERN = re.compile(
    r"据[^。；！？\n]{0,15}(报道|消息|介绍|统计|显示|公告|通报|披露)"
)
# 中文正文里直接跟半角标点才算混用；英文句内的逗号不是问题。
_CN_HALFWIDTH_PUNCT = re.compile(r"[\u4e00-\u9fff][,;:!?]")
_SEVERITY_ORDER = {
    SpecialCheckSeverity.BLOCKING: 0,
    SpecialCheckSeverity.WARNING: 1,
    SpecialCheckSeverity.INFO: 2,
}


class SpecialCheckAgent(BaseAgent[SpecialCheckInput, SpecialCheckOutput]):
    name = AgentName.SPECIAL_CHECKER

    def __init__(self, *, rules: SpecialCheckRules | None = None) -> None:
        self._rules = rules or load_special_check_rules()

    async def run(self, payload: SpecialCheckInput) -> SpecialCheckOutput:
        logger.info(
            "special_check start task_id=%s article_id=%s version=%d rules=%s",
            payload.task_id,
            payload.article_id,
            payload.article_version,
            self._rules.version,
        )
        try:
            issues = self._inspect(payload)
            result = self._result(issues)
            finding = SpecialCheckFinding(
                result=result,
                summary=self._summary(issues, result),
                issues=issues,
            )
            logger.info(
                "special_check completed task_id=%s result=%s issues=%d",
                payload.task_id,
                result,
                len(issues),
            )
            return SpecialCheckOutput(
                finding=finding,
                article_id=payload.article_id,
                article_version=payload.article_version,
            )
        except Exception as exc:  # noqa: BLE001 - 统一转成失败输出
            logger.warning("special_check failed task_id=%s", payload.task_id)
            return failure_for(SpecialCheckOutput, exc)

    # ------------------------------------------------------------------ 检查

    def _inspect(self, payload: SpecialCheckInput) -> list[SpecialCheckIssue]:
        title = payload.article.title.strip()
        content = payload.article.content
        issues: list[SpecialCheckIssue] = []

        issues.extend(self._sensitive_issues(f"{title}\n{content}"))
        issues.extend(self._phrase_issues(content))
        issues.extend(self._internal_term_issues(content))
        issues.extend(self._element_issues(payload, title, content))
        issues.extend(self._format_issues(content))

        issues.sort(key=lambda issue: _SEVERITY_ORDER[issue.severity])
        return issues

    def _sensitive_issues(self, text: str) -> list[SpecialCheckIssue]:
        issues: list[SpecialCheckIssue] = []
        for pattern in self._rules.sensitive_patterns:
            hits = list(pattern.regex.finditer(text))
            if not hits:
                continue
            issues.append(
                SpecialCheckIssue(
                    category=f"敏感信息-{pattern.name}",
                    severity=SpecialCheckSeverity.BLOCKING,
                    description=f"{pattern.description}，共 {len(hits)} 处",
                    suggestion=pattern.suggestion,
                )
            )
        return issues

    def _phrase_issues(self, content: str) -> list[SpecialCheckIssue]:
        issues: list[SpecialCheckIssue] = []
        for rule in self._rules.phrase_rules:
            matched = sorted({phrase for phrase in rule.phrases if phrase in content})
            if not matched:
                continue
            issues.append(
                SpecialCheckIssue(
                    category=rule.category,
                    severity=rule.severity,
                    description=f"{rule.description}：{'、'.join(matched)}",
                    suggestion=rule.suggestion,
                )
            )
        return issues

    def _internal_term_issues(self, content: str) -> list[SpecialCheckIssue]:
        matched = [term for term in self._rules.internal_terms if term in content]
        if not matched:
            return []
        return [
            SpecialCheckIssue(
                category="内部流程用语",
                severity=SpecialCheckSeverity.WARNING,
                description=f"正文仍包含内部处理用语：{'、'.join(matched)}",
                suggestion="面向读者交付前删除内部流程用语",
            )
        ]

    def _element_issues(
        self,
        payload: SpecialCheckInput,
        title: str,
        content: str,
    ) -> list[SpecialCheckIssue]:
        rules = self._rules.elements
        issues: list[SpecialCheckIssue] = []

        if len(title) > rules.title_max_chars:
            issues.append(
                SpecialCheckIssue(
                    category="要素完整性-标题",
                    severity=SpecialCheckSeverity.INFO,
                    description=f"标题 {len(title)} 字，超过建议上限 {rules.title_max_chars} 字",
                    suggestion="压缩标题长度，突出核心事实",
                )
            )

        if len(content.strip()) < rules.content_min_chars:
            issues.append(
                SpecialCheckIssue(
                    category="要素完整性-篇幅",
                    severity=SpecialCheckSeverity.INFO,
                    description=(
                        f"正文 {len(content.strip())} 字，低于建议下限 "
                        f"{rules.content_min_chars} 字"
                    ),
                    suggestion="补充事实背景与来源说明，避免稿件过短",
                )
            )

        if rules.require_sources and not payload.sources:
            issues.append(
                SpecialCheckIssue(
                    category="来源可追溯性",
                    severity=SpecialCheckSeverity.WARNING,
                    description="稿件没有关联任何来源资料，证据无法追溯",
                    suggestion="为关键事实补充可核查来源后再交付",
                )
            )

        if rules.require_source_mention and not any(
            hint in content for hint in _SOURCE_HINT
        ) and not _SOURCE_PATTERN.search(content):
            issues.append(
                SpecialCheckIssue(
                    category="来源可追溯性",
                    severity=SpecialCheckSeverity.INFO,
                    description="正文未出现来源或引用说明",
                    suggestion="在关键事实处标注资料来源",
                )
            )

        return issues

    def _format_issues(self, content: str) -> list[SpecialCheckIssue]:
        limit = self._rules.format.max_paragraph_chars
        issues: list[SpecialCheckIssue] = []

        paragraphs = [line.strip() for line in content.splitlines() if line.strip()]
        long_paragraphs = [
            index for index, text in enumerate(paragraphs, start=1) if len(text) > limit
        ]
        if long_paragraphs:
            issues.append(
                SpecialCheckIssue(
                    category="格式规范-段落",
                    severity=SpecialCheckSeverity.INFO,
                    description=(
                        f"第 {'、'.join(str(i) for i in long_paragraphs)} 段超过 "
                        f"{limit} 字，影响阅读"
                    ),
                    suggestion="按语义拆分长段落",
                )
            )

        has_cn_comma = "，" in content
        has_cn_halfwidth = _CN_HALFWIDTH_PUNCT.search(content) is not None
        if has_cn_comma and has_cn_halfwidth:
            issues.append(
                SpecialCheckIssue(
                    category="格式规范-标点",
                    severity=SpecialCheckSeverity.INFO,
                    description="中文正文中混用了半角标点（如“，”写成“,”）",
                    suggestion="中文正文统一使用全角标点",
                )
            )

        return issues

    # ------------------------------------------------------------------ 判定

    @staticmethod
    def _result(issues: list[SpecialCheckIssue]) -> SpecialCheckResult:
        if any(issue.severity == SpecialCheckSeverity.BLOCKING for issue in issues):
            return SpecialCheckResult.BLOCKED
        if any(issue.severity == SpecialCheckSeverity.WARNING for issue in issues):
            return SpecialCheckResult.WARNING
        return SpecialCheckResult.PASSED

    @staticmethod
    def _summary(
        issues: list[SpecialCheckIssue], result: SpecialCheckResult
    ) -> str:
        counts = {
            severity: sum(1 for issue in issues if issue.severity == severity)
            for severity in (
                SpecialCheckSeverity.BLOCKING,
                SpecialCheckSeverity.WARNING,
                SpecialCheckSeverity.INFO,
            )
        }
        if result == SpecialCheckResult.PASSED:
            if counts[SpecialCheckSeverity.INFO]:
                return (
                    "专项检查通过：未发现敏感信息与规范问题，"
                    f"另有 {counts[SpecialCheckSeverity.INFO]} 项格式提示"
                )
            return "专项检查通过：未发现敏感信息、表述规范与格式问题"

        parts = []
        if counts[SpecialCheckSeverity.BLOCKING]:
            parts.append(f"{counts[SpecialCheckSeverity.BLOCKING]} 项阻断问题")
        if counts[SpecialCheckSeverity.WARNING]:
            parts.append(f"{counts[SpecialCheckSeverity.WARNING]} 项警告")
        if counts[SpecialCheckSeverity.INFO]:
            parts.append(f"{counts[SpecialCheckSeverity.INFO]} 项格式提示")
        verdict = "不通过，需处理后重新检查" if result == SpecialCheckResult.BLOCKED else "需修改后再交付"
        return f"专项检查{verdict}：共发现{'、'.join(parts)}"
