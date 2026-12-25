import asyncio
from datetime import datetime, timezone

from app.db.session import dispose_db, init_db
from app.schemas.domain import (
    ArticleContent,
    FactCheckReport,
    SourceEvidence,
    SpecialCheckIssue,
    SpecialCheckReport,
    VerificationClaim,
)
from app.schemas.enums import (
    ClaimVerificationResult,
    FactCheckOverallResult,
    SpecialCheckResult,
    SpecialCheckSeverity,
)
from app.services.report_service import InMemoryReportStore, SqlReportStore


def _fact_report(version: int = 1, report_id: str = "FC_0001") -> FactCheckReport:
    return FactCheckReport(
        report_id=report_id,
        article_id="ART_0001",
        article_version=version,
        overall_result=FactCheckOverallResult.PASSED,
        claims=[
            VerificationClaim(
                claim="某高校开展试点",
                result=ClaimVerificationResult.VERIFIED,
                evidence=[
                    SourceEvidence(
                        source_id="SRC_0001",
                        url="https://example.com/article",
                        supporting_excerpt="校方公布试点信息。",
                    )
                ],
                reason="来源一致",
            )
        ],
        issues=[],
    )


def _special_report(version: int = 1, report_id: str = "SC_0001") -> SpecialCheckReport:
    return SpecialCheckReport(
        report_id=report_id,
        task_id="TASK_0001",
        article_id="ART_0001",
        article_version=version,
        result=SpecialCheckResult.WARNING,
        summary="专项检查需修改后再交付：共发现 1 项警告",
        issues=[
            SpecialCheckIssue(
                category="绝对化用语",
                severity=SpecialCheckSeverity.WARNING,
                description="使用绝对化表述",
                suggestion="改为限定表述",
            )
        ],
    )


def _run_sql_store_case(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path / 'reports.db'}"

    async def scenario():
        factory = await init_db(url)
        store = SqlReportStore(factory)
        await store.save_fact_check("TASK_0001", _fact_report(1, "FC_0001"))
        await store.save_fact_check("TASK_0001", _fact_report(2, "FC_0002"))
        await store.save_special_check("TASK_0001", _special_report(2, "SC_0002"))

        all_fact = await store.list_fact_check("TASK_0001")
        v2_fact = await store.list_fact_check("TASK_0001", version=2)
        v1_fact = await store.list_fact_check("TASK_0001", version=1)
        other_task = await store.list_fact_check("TASK_OTHER")
        special = await store.list_special_check("TASK_0001", version=2)

        # 同一 report_id 重复保存不会产生重复行
        await store.save_fact_check("TASK_0001", _fact_report(2, "FC_0002"))
        after_upsert = await store.list_fact_check("TASK_0001")

        await dispose_db()
        return all_fact, v2_fact, v1_fact, other_task, special, after_upsert

    return asyncio.run(scenario())


def test_sql_report_store_saves_and_filters_by_version(tmp_path):
    all_fact, v2_fact, v1_fact, other_task, special, after_upsert = (
        _run_sql_store_case(tmp_path)
    )

    assert [report.report_id for report in all_fact] == ["FC_0002", "FC_0001"]
    assert all_fact[0].article_version == 2
    assert [report.report_id for report in v2_fact] == ["FC_0002"]
    assert [report.report_id for report in v1_fact] == ["FC_0001"]
    assert other_task == []
    assert len(special) == 1
    assert special[0].result == SpecialCheckResult.WARNING
    assert special[0].issues[0].category == "绝对化用语"
    assert len(after_upsert) == 2


def test_in_memory_store_matches_sql_behaviour():
    async def scenario():
        store = InMemoryReportStore()
        await store.save_fact_check("TASK_0001", _fact_report(1, "FC_0001"))
        await store.save_fact_check("TASK_0001", _fact_report(2, "FC_0002"))
        await store.save_special_check("TASK_0001", _special_report(1, "SC_0001"))
        return (
            await store.list_fact_check("TASK_0001"),
            await store.list_fact_check("TASK_0001", version=2),
            await store.list_special_check("TASK_0001", version=1),
        )

    fact_reports, version_two, special_reports = asyncio.run(scenario())

    assert [report.report_id for report in fact_reports] == ["FC_0002", "FC_0001"]
    assert [report.report_id for report in version_two] == ["FC_0002"]
    assert [report.report_id for report in special_reports] == ["SC_0001"]
