from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.schemas.article import ArticleVersion


class ArticleVersionRecord(Base):
    __tablename__ = "article_versions"
    __table_args__ = (
        UniqueConstraint("article_id", "version_number", name="uq_article_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(
        ForeignKey("tasks.task_id"), index=True, nullable=False
    )
    article_id: Mapped[str] = mapped_column(String(64), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(
        Text().with_variant(LONGTEXT(), "mysql"), nullable=False
    )
    editor_name: Mapped[str] = mapped_column(String(16), nullable=False)
    change_summary: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    @classmethod
    def from_version(cls, version: ArticleVersion) -> "ArticleVersionRecord":
        return cls(**version.model_dump())

    def to_version(self) -> ArticleVersion:
        return ArticleVersion(
            task_id=self.task_id,
            article_id=self.article_id,
            version_number=self.version_number,
            title=self.title,
            content=self.content,
            editor_name=self.editor_name,
            change_summary=self.change_summary,
            created_at=(
                self.created_at.replace(tzinfo=timezone.utc)
                if self.created_at.tzinfo is None
                else self.created_at
            ),
        )
