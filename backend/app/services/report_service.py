"""报告存储：核查报告与专项检查报告的保存与按任务 / 版本查询。"""

from __future__ import annotations

from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.report import FactCheckReportRecord, SpecialCheckReportRecord
from app.schemas.domain import FactCheckReport, SpecialCheckReport


class ReportStore(Protocol):
    async def save_fact_check(
        self, task_id: str, report: FactCheckReport
    ) -> None: ...

    async def save_special_check(
        self, task_id: str, report: SpecialCheckReport
    ) -> None: ...

    async def list_fact_check(
        self, task_id: str, *, version: int | None = None
    ) -> list[FactCheckReport]: ...

    async def list_special_check(
        self, task_id: str, *, version: int | None = None
    ) -> list[SpecialCheckReport]: ...


class SqlReportStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def save_fact_check(
        self, task_id: str, report: FactCheckReport
    ) -> None:
        async with self._session_factory() as session:
            async with session.begin():
                record = await session.get(FactCheckReportRecord, report.report_id)
                if record is None:
                    session.add(FactCheckReportRecord.from_report(task_id, report))
                else:
                    record.task_id = task_id
                    record.article_id = report.article_id
                    record.article_version = report.article_version
                    record.overall_result = str(report.overall_result)
                    record.payload = FactCheckReportRecord.from_report(
                        task_id, report
                    ).payload

    async def save_special_check(
        self, task_id: str, report: SpecialCheckReport
    ) -> None:
        async with self._session_factory() as session:
            async with session.begin():
                record = await session.get(SpecialCheckReportRecord, report.report_id)
                if record is None:
                    session.add(SpecialCheckReportRecord.from_report(task_id, report))
                else:
                    record.task_id = task_id
                    record.article_id = report.article_id
                    record.article_version = report.article_version
                    record.result = str(report.result)
                    record.summary = report.summary
                    record.payload = SpecialCheckReportRecord.from_report(
                        task_id, report
                    ).payload

    async def list_fact_check(
        self, task_id: str, *, version: int | None = None
    ) -> list[FactCheckReport]:
        query = select(FactCheckReportRecord).where(
            FactCheckReportRecord.task_id == task_id
        )
        if version is not None:
            query = query.where(FactCheckReportRecord.article_version == version)
        query = query.order_by(FactCheckReportRecord.article_version.desc())
        async with self._session_factory() as session:
            records = (await session.scalars(query)).all()
            return [record.to_report() for record in records]

    async def list_special_check(
        self, task_id: str, *, version: int | None = None
    ) -> list[SpecialCheckReport]:
        query = select(SpecialCheckReportRecord).where(
            SpecialCheckReportRecord.task_id == task_id
        )
        if version is not None:
            query = query.where(SpecialCheckReportRecord.article_version == version)
        query = query.order_by(SpecialCheckReportRecord.article_version.desc())
        async with self._session_factory() as session:
            records = (await session.scalars(query)).all()
            return [record.to_report() for record in records]


class InMemoryReportStore:
    """测试与联调用的内存实现，行为与 SQL 实现保持一致。"""

    def __init__(self) -> None:
        self._fact_check: list[tuple[str, FactCheckReport]] = []
        self._special_check: list[tuple[str, SpecialCheckReport]] = []

    async def save_fact_check(
        self, task_id: str, report: FactCheckReport
    ) -> None:
        self._fact_check = [
            (existing_task, existing)
            for existing_task, existing in self._fact_check
            if existing.report_id != report.report_id
        ]
        self._fact_check.append((task_id, report))

    async def save_special_check(
        self, task_id: str, report: SpecialCheckReport
    ) -> None:
        self._special_check = [
            (existing_task, existing)
            for existing_task, existing in self._special_check
            if existing.report_id != report.report_id
        ]
        self._special_check.append((task_id, report))

    async def list_fact_check(
        self, task_id: str, *, version: int | None = None
    ) -> list[FactCheckReport]:
        items = [
            report
            for owner, report in self._fact_check
            if owner == task_id and (version is None or report.article_version == version)
        ]
        return sorted(items, key=lambda item: item.article_version, reverse=True)

    async def list_special_check(
        self, task_id: str, *, version: int | None = None
    ) -> list[SpecialCheckReport]:
        items = [
            report
            for owner, report in self._special_check
            if owner == task_id and (version is None or report.article_version == version)
        ]
        return sorted(items, key=lambda item: item.article_version, reverse=True)
