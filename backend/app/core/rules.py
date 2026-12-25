"""专项检查规则集：从 YAML 读取可配置的内容规范与敏感信息规则。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.schemas.enums import SpecialCheckSeverity

_RULE_ROOT = Path(__file__).resolve().parent.parent / "prompts" / "rules"
DEFAULT_RULES_PATH = _RULE_ROOT / "special_check.yaml"


class RuleConfigError(ValueError):
    """规则文件缺失或格式错误。"""


@dataclass(frozen=True)
class SensitivePattern:
    name: str
    regex: re.Pattern[str]
    description: str
    suggestion: str


@dataclass(frozen=True)
class PhraseRule:
    category: str
    severity: SpecialCheckSeverity
    description: str
    suggestion: str
    phrases: tuple[str, ...]


@dataclass(frozen=True)
class ElementRules:
    title_max_chars: int = 40
    content_min_chars: int = 200
    require_source_mention: bool = True
    require_sources: bool = True


@dataclass(frozen=True)
class FormatRules:
    max_paragraph_chars: int = 500


@dataclass(frozen=True)
class SpecialCheckRules:
    version: str = "v1"
    elements: ElementRules = field(default_factory=ElementRules)
    format: FormatRules = field(default_factory=FormatRules)
    internal_terms: tuple[str, ...] = ()
    sensitive_patterns: tuple[SensitivePattern, ...] = ()
    phrase_rules: tuple[PhraseRule, ...] = ()

    @staticmethod
    def _boolean(data: dict[str, Any], key: str, default: bool) -> bool:
        value = data.get(key, default)
        if not isinstance(value, bool):
            raise RuleConfigError(f"{key} 必须配置为布尔值")
        return value

    @staticmethod
    def _integer(
        data: dict[str, Any], key: str, default: int, *, minimum: int
    ) -> int:
        value = data.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise RuleConfigError(f"{key} 必须是大于等于 {minimum} 的整数")
        return value

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SpecialCheckRules":
        if not isinstance(data, dict):
            raise RuleConfigError("专项检查规则文件格式错误：顶层必须是映射")

        elements_raw = data.get("elements") or {}
        format_raw = data.get("format") or {}
        if not isinstance(elements_raw, dict) or not isinstance(format_raw, dict):
            raise RuleConfigError("elements / format 配置格式错误")

        patterns: list[SensitivePattern] = []
        for item in data.get("sensitive_patterns") or []:
            if not isinstance(item, dict):
                raise RuleConfigError("sensitive_patterns 条目格式错误")
            name = str(item.get("name") or "").strip()
            raw_pattern = str(item.get("pattern") or "").strip()
            if not name or not raw_pattern:
                raise RuleConfigError("sensitive_patterns 缺少 name 或 pattern")
            try:
                compiled = re.compile(raw_pattern)
            except re.error as exc:
                raise RuleConfigError(
                    f"敏感信息规则「{name}」正则无法编译：{exc}"
                ) from exc
            patterns.append(
                SensitivePattern(
                    name=name,
                    regex=compiled,
                    description=str(item.get("description") or f"正文包含{name}"),
                    suggestion=str(
                        item.get("suggestion") or f"删除或脱敏处理{name}后再提交"
                    ),
                )
            )

        phrase_rules: list[PhraseRule] = []
        for item in data.get("phrase_rules") or []:
            if not isinstance(item, dict):
                raise RuleConfigError("phrase_rules 条目格式错误")
            category = str(item.get("category") or "").strip()
            phrases = tuple(
                str(phrase).strip()
                for phrase in (item.get("phrases") or [])
                if str(phrase).strip()
            )
            if not category or not phrases:
                raise RuleConfigError("phrase_rules 缺少 category 或 phrases")
            try:
                severity = SpecialCheckSeverity(str(item.get("severity") or "WARNING"))
            except ValueError as exc:
                raise RuleConfigError(
                    f"表述规则「{category}」severity 取值非法"
                ) from exc
            phrase_rules.append(
                PhraseRule(
                    category=category,
                    severity=severity,
                    description=str(item.get("description") or category),
                    suggestion=str(item.get("suggestion") or "按内容规范调整表述"),
                    phrases=phrases,
                )
            )

        internal_terms = tuple(
            str(term).strip()
            for term in (data.get("internal_terms") or [])
            if str(term).strip()
        )

        return cls(
            version=str(data.get("version") or "v1"),
            elements=ElementRules(
                title_max_chars=cls._integer(
                    elements_raw, "title_max_chars", 40, minimum=1
                ),
                content_min_chars=cls._integer(
                    elements_raw, "content_min_chars", 200, minimum=0
                ),
                require_source_mention=cls._boolean(
                    elements_raw, "require_source_mention", True
                ),
                require_sources=cls._boolean(
                    elements_raw, "require_sources", True
                ),
            ),
            format=FormatRules(
                max_paragraph_chars=cls._integer(
                    format_raw, "max_paragraph_chars", 500, minimum=1
                ),
            ),
            internal_terms=internal_terms,
            sensitive_patterns=tuple(patterns),
            phrase_rules=tuple(phrase_rules),
        )

    @classmethod
    def load(cls, path: str | Path | None = None) -> "SpecialCheckRules":
        target = Path(path) if path is not None else DEFAULT_RULES_PATH
        if not target.exists():
            raise RuleConfigError(f"专项检查规则文件不存在：{target}")
        with target.open("r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
        return cls.from_dict(data)


@lru_cache
def load_special_check_rules() -> SpecialCheckRules:
    return SpecialCheckRules.load()
