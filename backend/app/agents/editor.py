from __future__ import annotations

import logging
import re

from pydantic import Field, field_validator

from app.agents.base import BaseAgent
from app.agents.contracts import EditorInput, EditorOutput
from app.agents.runtime import complete_validated, dump_json, failure, failure_for
from app.agents.sources import dedupe_strings
from app.core.llm import LLMClient, OpenAICompatibleClient
from app.prompts.loader import load_prompt
from app.schemas.base import StrictModel
from app.schemas.domain import ArticleContent, EditingReport
from app.schemas.enums import AgentName, RevisionTarget

logger = logging.getLogger(__name__)


class EditorPayload(StrictModel):
    title: str = Field(min_length=1)
    content: str = Field(min_length=1)
    structure_changes: str = Field(min_length=1)
    language_changes: str = Field(min_length=1)
    content_changes: str = Field(min_length=1)
    source_issues: list[str] = Field(default_factory=list)

    @field_validator("source_issues")
    @classmethod
    def _clean_issues(cls, value: list[str]) -> list[str]:
        return dedupe_strings(value)

    @field_validator(
        "title",
        "content",
        "structure_changes",
        "language_changes",
        "content_changes",
        mode="before",
    )
    @classmethod
    def _strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


def _source_issues(payload: EditorInput, article: ArticleContent) -> list[str]:
    if payload.sources is None:
        return []
    if not payload.sources:
        return ["没有可用资料来源，请补充可核查的资料后再编辑"]
    issues = []
    if not any((source.summary or "").strip() for source in payload.sources):
        issues.append("现有来源均缺少资料摘要，请补充支持正文事实的材料")
    available = {source.source_id for source in payload.sources}
    cited = re.findall(r"\[(SRC_\d+)\]", f"{article.title}\n{article.content}")
    unknown = sorted(set(cited) - available)
    if unknown:
        issues.append(f"稿件引用了不存在的来源：{'、'.join(unknown)}，请补充或核对")
    return issues


def _needs_research(payload: EditorInput, issues: list[str]) -> EditorOutput:
    # A source gap is business feedback for C, not a runtime failure.
    return EditorOutput(
        edited_article=payload.draft.model_copy(deep=True),
        editing_report=EditingReport(
            structure_changes="资料不足，保留原稿结构，待补采后编辑",
            language_changes="资料不足，保留原稿表达，避免改动未经支持的事实",
            content_changes="资料不足：" + "；".join(issues),
        ),
        source_issues=issues,
        version=payload.current_version + 1,
    )


class EditorAgent(BaseAgent[EditorInput, EditorOutput]):
    name = AgentName.EDITOR

    def __init__(self, *, llm: LLMClient | None = None) -> None:
        self._llm = llm or OpenAICompatibleClient()

    async def run(self, payload: EditorInput) -> EditorOutput:
        logger.info("editor start task_id=%s", payload.task_id)
        if (
            payload.revision_request is not None
            and payload.revision_request.target != RevisionTarget.EDITOR
        ):
            return failure(
                EditorOutput,
                "INVALID_REVISION_TARGET",
                "编辑节点只能处理 target=editor 的修改要求",
            )

        try:
            issues = _source_issues(payload, payload.draft)
            if issues:
                return _needs_research(payload, issues)
            spec = load_prompt("editor", "edit_article")
            result = await complete_validated(
                self._llm,
                spec,
                context={
                    "requirements_json": dump_json(payload.requirements),
                    "draft_json": dump_json(payload.draft),
                    "sources_json": dump_json(payload.sources)
                    if payload.sources is not None
                    else "未提供来源上下文；不能据此认定无来源",
                    "revision_json": dump_json(payload.revision_request)
                    if payload.revision_request
                    else "",
                    "review_comments": payload.review_comments or "",
                    "fact_check_json": dump_json(payload.fact_check_report)
                    if payload.fact_check_report
                    else "",
                },
                validate=lambda data: EditorPayload.model_validate(data),
            )

            article = ArticleContent(title=result.title, content=result.content)
            issues = dedupe_strings(
                result.source_issues + _source_issues(payload, article)
            )
            if issues:
                return _needs_research(payload, issues)
            version = payload.current_version + 1
            output = EditorOutput(
                edited_article=article,
                editing_report=EditingReport(
                    structure_changes=result.structure_changes,
                    language_changes=result.language_changes,
                    content_changes=result.content_changes,
                ),
                version=version,
            )
            logger.info(
                "editor completed task_id=%s version=%d",
                payload.task_id,
                version,
            )
            return output
        except Exception as exc:
            output = failure_for(EditorOutput, exc)
            logger.warning(
                "editor failed task_id=%s code=%s",
                payload.task_id,
                output.error.code if output.error else "unknown",
            )
            return output
