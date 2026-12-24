import asyncio

from app.agents.contracts import SpecialCheckInput
from app.agents.special_check import SpecialCheckAgent
from app.schemas.domain import (
    ArticleContent,
    FactCheckReport,
    SourceEvidence,
    VerificationClaim,
)
from app.schemas.enums import (
    ClaimVerificationResult,
    FactCheckOverallResult,
    SpecialCheckResult,
    SpecialCheckSeverity,
)
from tests.fakes import make_source

CLEAN_CONTENT = (
    "某高校近日公布人工智能课程试点情况，相关负责人在发布会上介绍了课程设置与选课人数。"
    "据校方提供的材料显示，首批试点覆盖三个学院，课程内容包括基础理论、工具实践与伦理讨论。"
    "校方介绍，课程采取小班授课方式，每个班级配备一名主讲教师与一名助教，"
    "学生在完成理论学习后需要提交小组项目，项目成绩计入课程总评。"
    "参与试点的教师表示，学生对工具实践环节的反馈较为积极，但课程难度仍需调整。"
    "学校表示，后续将根据教学反馈调整课程结构，并逐步扩大试点范围。来源：校方公开材料。"
)


def _fact_report(version: int = 1) -> FactCheckReport:
    return FactCheckReport(
        report_id="FC_0001",
        article_id="ART_0001",
        article_version=version,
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


def _payload(
    *,
    title: str = "某高校推进人工智能课程试点",
    content: str = CLEAN_CONTENT,
    sources: bool = True,
    version: int = 1,
) -> SpecialCheckInput:
    return SpecialCheckInput(
        task_id="TASK_0001",
        article_id="ART_0001",
        article=ArticleContent(title=title, content=content),
        article_version=version,
        fact_check_report=_fact_report(version),
        sources=[make_source()] if sources else [],
    )


def _run(payload: SpecialCheckInput, agent: SpecialCheckAgent | None = None):
    result = asyncio.run((agent or SpecialCheckAgent()).run(payload))
    assert result.status == "COMPLETED", result.error
    return result.finding


def test_clean_article_passes():
    finding = _run(_payload())

    assert finding.result == SpecialCheckResult.PASSED
    assert finding.issues == []
    assert "通过" in finding.summary


def test_phone_number_blocks_article():
    finding = _run(_payload(content=CLEAN_CONTENT + "报名联系电话 13812345678。"))

    assert finding.result == SpecialCheckResult.BLOCKED
    categories = [issue.category for issue in finding.issues]
    assert any("手机号" in category for category in categories)
    blocking = [issue for issue in finding.issues if issue.severity == SpecialCheckSeverity.BLOCKING]
    assert len(blocking) == 1
    assert finding.issues[0].severity == SpecialCheckSeverity.BLOCKING
    assert "1 项阻断" in finding.summary


def test_absolute_wording_warns():
    finding = _run(_payload(content=CLEAN_CONTENT + "该校的教学模式是全国第一。"))

    assert finding.result == SpecialCheckResult.WARNING
    assert any(issue.category == "绝对化用语" for issue in finding.issues)
    assert all(
        issue.severity != SpecialCheckSeverity.BLOCKING for issue in finding.issues
    )


def test_missing_sources_warn():
    finding = _run(_payload(sources=False))

    assert finding.result == SpecialCheckResult.WARNING
    assert any(issue.category == "来源可追溯性" for issue in finding.issues)


def test_internal_term_warns():
    finding = _run(_payload(content=CLEAN_CONTENT + "（本稿为待发布版本，请勿外传）"))

    assert finding.result == SpecialCheckResult.WARNING
    assert any(issue.category == "内部流程用语" for issue in finding.issues)


def test_blocking_outranks_warning():
    content = CLEAN_CONTENT + "该校的教学模式是全国第一，联系人 13900001111。"
    finding = _run(_payload(content=content))

    assert finding.result == SpecialCheckResult.BLOCKED
    severities = [issue.severity for issue in finding.issues]
    assert severities == sorted(
        severities,
        key=lambda item: {
            SpecialCheckSeverity.BLOCKING: 0,
            SpecialCheckSeverity.WARNING: 1,
            SpecialCheckSeverity.INFO: 2,
        }[item],
    )


def test_output_binds_article_version():
    result = asyncio.run(SpecialCheckAgent().run(_payload(version=4)))

    assert result.status == "COMPLETED"
    assert result.article_version == 4
    assert result.article_id == "ART_0001"
    assert result.finding is not None


def test_chinese_halfwidth_punctuation_reports_format_hint():
    finding = _run(_payload(content=CLEAN_CONTENT + "课程安排如下,每周两次集中授课。"))

    assert finding.result == SpecialCheckResult.PASSED
    assert any(issue.category == "格式规范-标点" for issue in finding.issues)


def test_english_commas_do_not_trigger_punctuation_hint():
    finding = _run(
        _payload(
            content=CLEAN_CONTENT
            + "The course, according to the school, is optional."
        )
    )

    assert not any(issue.category == "格式规范-标点" for issue in finding.issues)


def test_reported_phrasing_counts_as_source_mention():
    content = CLEAN_CONTENT.replace("据校方提供的材料显示，", "").replace(
        "来源：校方公开材料。", "据报道，该课程将于明年扩大试点。"
    )
    finding = _run(_payload(content=content))

    assert not any(
        "未出现来源" in issue.description for issue in finding.issues
    )
