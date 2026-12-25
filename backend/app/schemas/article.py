"""Immutable article snapshots and the public article API contracts."""

from datetime import datetime
from typing import Literal

from pydantic import ConfigDict, Field, field_validator

from app.core.utils import utc_now
from app.schemas.base import StrictModel

EditorName = Literal["reporter", "editor", "human", "unknown"]


class ArticleRevision(StrictModel):
    editor_name: EditorName
    change_summary: str = Field(min_length=1)
    created_at: datetime = Field(default_factory=utc_now)


class ArticleVersionSummary(StrictModel):
    model_config = ConfigDict(frozen=True)

    task_id: str
    article_id: str
    version_number: int = Field(ge=1)
    title: str
    editor_name: EditorName
    change_summary: str
    created_at: datetime


class ArticleVersion(ArticleVersionSummary):
    content: str


class ArticleVersionList(StrictModel):
    items: list[ArticleVersionSummary]


class ManualEditRequest(StrictModel):
    base_version: int = Field(ge=1, strict=True)
    title: str = Field(min_length=1, max_length=500)
    content: str = Field(min_length=1, max_length=100_000)
    change_summary: str = Field(min_length=1, max_length=2000)

    @field_validator("title", "content", "change_summary")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("内容不能为空白")
        # Preserve the exact submitted text, including paragraph whitespace.
        return value
