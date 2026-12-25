"""核查报告与专项检查报告的持久化模型。

报告只增不改：同一稿件版本重新检查会生成新的 report_id，历史报告保留，
保证「报告关联正确版本」这一不变量在数据库中同样成立。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.schemas.domain import FactCheckReport, SpecialCheckReport


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class FactCheckReportRecord(Base):
    __tablename__ = "fact_check_reports"
    __table_args__ = (Index("ix_fact_check_report_task", "task_id"),)

    report_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), nullable=False)
    article_id: Mapped[str] = mapped_column(String(64), nullable=False)
    article_version: Mapped[int] = mapped_column(Integer, nullable=False)
    overall_result: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )

    @classmethod
    def from_report(cls, task_id: str, report: FactCheckReport) -> "FactCheckReportRecord":
        return cls(
            report_id=report.report_id,
            task_id=task_id,
            article_id=report.article_id,
            article_version=report.article_version,
            overall_result=str(report.overall_result),
            payload=json.dumps(report.model_dump(mode="json"), ensure_ascii=False),
            created_at=report.created_at,
        )

    def to_report(self) -> FactCheckReport:
        return FactCheckReport.model_validate(json.loads(self.payload))


class SpecialCheckReportRecord(Base):
    __tablename__ = "special_check_reports"
    __table_args__ = (Index("ix_special_check_report_task", "task_id"),)

    report_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), nullable=False)
    article_id: Mapped[str] = mapped_column(String(64), nullable=False)
    article_version: Mapped[int] = mapped_column(Integer, nullable=False)
    result: Mapped[str] = mapped_column(String(20), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )

    @classmethod
    def from_report(
        cls, task_id: str, report: SpecialCheckReport
    ) -> "SpecialCheckReportRecord":
        return cls(
            report_id=report.report_id,
            task_id=task_id,
            article_id=report.article_id,
            article_version=report.article_version,
            result=str(report.result),
            summary=report.summary,
            payload=json.dumps(report.model_dump(mode="json"), ensure_ascii=False),
            checked_at=report.checked_at,
        )

    def to_report(self) -> SpecialCheckReport:
        return SpecialCheckReport.model_validate(json.loads(self.payload))


def report_payload(report: Any) -> dict[str, Any]:
    """供接口层统一输出的字典形式。"""
    return report.model_dump(mode="json")
