import asyncio

import pytest
from pydantic import ValidationError

from app.agents.contracts import DeliveryPreparationInput
from app.agents.delivery import DeliveryPreparationAgent
from app.api.routes.tasks import render_delivery_markdown
from app.schemas.domain import (
    ArticleContent,
    DeliveryPackage,
    FactCheckReport,
    SourceEvidence,
    SpecialCheckReport,
    VerificationClaim,
)
from app.schemas.enums import (
    ClaimVerificationResult,
    FactCheckOverallResult,
    SpecialCheckResult,
)
from tests.fakes import make_source

TITLE = "某高校推进人工智能课程试点"
CONTENT = (
    "某高校近日公布人工智能课程试点情况，首批试点覆盖三个学院。"
    "据校方提供的材料显示，课程内容包括基础理论、工具实践与伦理讨论。"
)


def _fact_report() -> FactCheckReport:
    return FactCheckReport(
        report_id="FC_0001",
        article_id="ART_0001",
        article_version=1,
        overall_result=FactCheckOverallResult.PASSED,
        claims=[
            VerificationClaim(
                claim="某高校开展人工智能课程试点",
                result=ClaimVerificationResult.VERIFIED,
                evidence=[
                    SourceEvidence(
                        source_id="SRC_0001",
                        url="https://example.com/article",
                        supporting_excerpt="校方公布试点覆盖三个学院。",
                    )
                ],
                reason="来源与正文表述一致",
            )
        ],
        issues=[],
    )


def _special_report() -> SpecialCheckReport:
    return SpecialCheckReport(
        report_id="SC_0001",
        task_id="TASK_0001",
        article_id="ART_0001",
        article_version=1,
        result=SpecialCheckResult.PASSED,
        summary="专项检查通过：未发现敏感信息、表述规范与格式问题",
    )


def _payload() -> DeliveryPreparationInput:
    return DeliveryPreparationInput(
        task_id="TASK_0001",
        article_id="ART_0001",
        article=ArticleContent(title=TITLE, content=CONTENT),
        article_version=1,
        fact_check_report=_fact_report(),
        special_check_report=_special_report(),
        sources=[make_source()],
    )


def _run() -> DeliveryPackage:
    result = asyncio.run(DeliveryPreparationAgent().run(_payload()))
    assert result.status == "COMPLETED", result.error
    assert result.package is not None
    return result.package


def test_package_carries_article_sources_and_summaries():
    package = _run()

    assert package.title == TITLE
    assert package.content == CONTENT
    assert package.source_ids == ["SRC_0001"]
    assert [source.source_id for source in package.sources] == ["SRC_0001"]
    assert package.export_filename == "ART_0001-v1.md"
    assert "PASSED" in package.fact_check_summary
    assert "1 条断言" in package.fact_check_summary
    assert "PASSED" in package.special_check_summary


def test_package_keeps_report_ids_bound_to_version():
    package = _run()

    assert package.article_version == 1
    assert package.fact_check_report_id == "FC_0001"
    assert package.special_check_report_id == "SC_0001"


def test_markdown_export_contains_material_and_sources():
    document = render_delivery_markdown(_run())

    assert document.startswith(f"# {TITLE}")
    assert CONTENT in document
    assert "## 来源清单" in document
    assert "SRC_0001" in document
    assert "https://example.com/article" in document
    assert "## 核查与检查结论" in document
    assert "系统不执行对外发布" in document


def test_package_rejects_source_ids_without_matching_sources():
    with pytest.raises(ValidationError, match="source_ids"):
        DeliveryPackage(
            package_id="DLV_0001",
            task_id="TASK_0001",
            article_id="ART_0001",
            article_version=1,
            fact_check_report_id="FC_0001",
            special_check_report_id="SC_0001",
            source_ids=["SRC_9999"],
            sources=[make_source()],
        )


def test_package_derives_source_ids_from_sources():
    package = DeliveryPackage(
        package_id="DLV_0002",
        task_id="TASK_0001",
        article_id="ART_0001",
        article_version=1,
        fact_check_report_id="FC_0001",
        special_check_report_id="SC_0001",
        sources=[make_source()],
    )

    assert package.source_ids == ["SRC_0001"]


def test_package_rejects_special_report_from_another_task():
    payload = _payload().model_dump(mode="json")
    payload["special_check_report"]["task_id"] = "TASK_OTHER"

    with pytest.raises(ValidationError, match="special_check_report.task_id"):
        DeliveryPreparationInput.model_validate(payload)
