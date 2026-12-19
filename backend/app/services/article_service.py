"""Read article history and export exactly the approved delivery version."""

import re
from dataclasses import dataclass
from typing import Literal

from app.core.errors import BusyError, ConflictError, NotFoundError
from app.core.utils import generate_id
from app.schemas.article import ArticleVersion
from app.schemas.enums import (
    ChiefDecision,
    FactCheckOverallResult,
    HumanDecision,
    SpecialCheckResult,
    TaskStatus,
)
from app.services.task_service import TaskService

ExportFormat = Literal["txt", "md"]


@dataclass(frozen=True)
class ArticleExport:
    content: bytes
    filename: str
    media_type: str
    version: int


class ArticleService:
    def __init__(self, tasks: TaskService) -> None:
        self._tasks = tasks

    async def get_current(self, task_id: str) -> ArticleVersion:
        state = await self._tasks.get_task(task_id)
        if state.article_version is None:
            raise NotFoundError("稿件尚未生成")
        return await self._tasks.get_article_version(task_id, state.article_version)

    async def export(self, task_id: str, *, format: ExportFormat) -> ArticleExport:
        if format not in {"txt", "md"}:
            raise ValueError("不支持的导出格式")
        await self._tasks.get_task(task_id)
        token = generate_id("EXPORT")
        if not await self._tasks.try_acquire_lock(task_id, token):
            raise BusyError("任务正在执行，请稍后导出")
        try:
            state = await self._tasks.get_task(task_id)
            package = state.delivery_package
            fact = state.fact_check_report
            special = state.special_check_report
            if state.task_status not in {TaskStatus.PENDING_REVIEW, TaskStatus.DELIVERED}:
                raise ConflictError("当前任务尚未完成审核，不能导出审核稿")
            if (
                package is None
                or fact is None
                or special is None
                or state.edited_article is None
                or not (
                    state.chief_decision == ChiefDecision.APPROVE
                    or state.human_decision == HumanDecision.APPROVE
                )
                or fact.overall_result == FactCheckOverallResult.FAILED
                or special.result == SpecialCheckResult.BLOCKED
            ):
                raise ConflictError("交付材料或审核结果无效，不能导出审核稿")
            if (
                package.task_id != task_id
                or special.task_id != task_id
                or not (
                    package.article_id == state.article_id
                    == fact.article_id == special.article_id
                )
                or not (
                    package.article_version == state.article_version
                    == fact.article_version == special.article_version
                )
                or package.fact_check_report_id != fact.report_id
                or package.special_check_report_id != special.report_id
            ):
                raise ConflictError("交付材料与稿件、报告版本不一致")
            try:
                snapshot = await self._tasks.get_article_version(
                    task_id, package.article_version
                )
            except NotFoundError as exc:
                raise ConflictError("交付稿件的历史版本缺失，不能导出") from exc
            if (
                snapshot.article_id != package.article_id
                or snapshot.title != state.edited_article.title
                or snapshot.content != state.edited_article.content
            ):
                raise ConflictError("交付稿件内容与已保存版本不一致")

            # Resolve only the approved package's references, in its saved order.
            if (
                not package.source_ids
                or len(set(package.source_ids)) != len(package.source_ids)
            ):
                raise ConflictError("交付包来源列表为空或重复，不能导出")
            sources = {}
            for source in state.research_sources:
                if source.source_id in package.source_ids:
                    if source.source_id in sources:
                        raise ConflictError("交付来源编号不唯一，不能导出")
                    sources[source.source_id] = source
            if any(source_id not in sources for source_id in package.source_ids):
                raise ConflictError("交付包绑定的来源缺失，不能导出")

            references = []
            for index, source_id in enumerate(package.source_ids, start=1):
                source = sources[source_id]
                lines = [
                    f"{index}. [{source.source_id}] {source.title}",
                    f"   URL: {source.url}",
                ]
                if source.publisher:
                    lines.append(f"   发布机构: {source.publisher}")
                if source.published_at:
                    lines.append(f"   发布时间: {source.published_at.isoformat()}")
                references.append("\n".join(lines))

            # Append references without trimming or rewriting the saved title/body.
            title = f"# {snapshot.title}" if format == "md" else snapshot.title
            heading = "## 参考来源" if format == "md" else "参考来源"
            text = (
                f"{title}\n\n{snapshot.content}\n\n{heading}\n\n"
                + "\n\n".join(references)
            )
            safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", snapshot.article_id)[:64]
            return ArticleExport(
                content=text.encode("utf-8"),
                filename=f"newsroom_{safe_id}_v{snapshot.version_number}.{format}",
                media_type="text/markdown" if format == "md" else "text/plain",
                version=snapshot.version_number,
            )
        finally:
            await self._tasks.release_lock(task_id, token)
