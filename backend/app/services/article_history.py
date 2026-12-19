"""Shared snapshot rules for the memory and SQL stores; no workflow control."""

from app.core.errors import ConflictError
from app.graph.state import NewsTaskState
from app.schemas.article import ArticleVersion


def snapshot_article(state: NewsTaskState) -> ArticleVersion | None:
    article = state.edited_article or state.draft_article
    if article is None or state.article_id is None or state.article_version is None:
        return None
    revision = state.article_revision
    return ArticleVersion(
        task_id=state.task_id,
        article_id=state.article_id,
        version_number=state.article_version,
        title=article.title,
        content=article.content,
        editor_name=revision.editor_name if revision else "unknown",
        change_summary=(
            revision.change_summary if revision else "从旧任务快照归档，原修改者未记录"
        ),
        created_at=revision.created_at if revision else state.updated_at,
    )


def ensure_same_article(existing: ArticleVersion, incoming: ArticleVersion) -> None:
    if (
        existing.task_id != incoming.task_id
        or existing.article_id != incoming.article_id
        or existing.version_number != incoming.version_number
        or existing.title != incoming.title
        or existing.content != incoming.content
    ):
        raise ConflictError("已保存的稿件版本不可覆盖，请创建新版本")


def ensure_version_progress(previous: NewsTaskState, incoming: NewsTaskState) -> None:
    if previous.article_id is None:
        return
    if (
        incoming.article_id != previous.article_id
        or (incoming.article_version or 0) < (previous.article_version or 0)
    ):
        raise ConflictError("稿件版本已更新，请刷新后重试")
