"""预发布材料准备：把稿件、来源与两份检查结论打包成可复核、可导出的材料。

系统只准备待发布材料，不执行对外发布；用户复核后自行提交外部渠道。
"""

from app.agents.base import BaseAgent
from app.agents.contracts import (
    DeliveryPreparationInput,
    DeliveryPreparationOutput,
)
from app.core.utils import generate_id
from app.schemas.domain import DeliveryPackage
from app.schemas.enums import AgentName, ClaimVerificationResult


class DeliveryPreparationAgent(
    BaseAgent[DeliveryPreparationInput, DeliveryPreparationOutput]
):
    name = AgentName.DELIVERY_PREPARER

    async def run(
        self, payload: DeliveryPreparationInput
    ) -> DeliveryPreparationOutput:
        package = DeliveryPackage(
            package_id=generate_id("DLV"),
            task_id=payload.task_id,
            article_id=payload.article_id,
            article_version=payload.article_version,
            fact_check_report_id=payload.fact_check_report.report_id,
            special_check_report_id=payload.special_check_report.report_id,
            source_ids=[source.source_id for source in payload.sources],
            sources=list(payload.sources),
            title=payload.article.title,
            content=payload.article.content,
            fact_check_summary=self._fact_check_summary(payload),
            special_check_summary=self._special_check_summary(payload),
            export_filename=f"{payload.article_id}-v{payload.article_version}.md",
            note="预发布材料已准备，等待用户复核与导出；系统不执行对外发布。",
        )
        return DeliveryPreparationOutput(package=package)

    @staticmethod
    def _fact_check_summary(payload: DeliveryPreparationInput) -> str:
        report = payload.fact_check_report
        verified = sum(
            1
            for claim in report.claims
            if claim.result == ClaimVerificationResult.VERIFIED
        )
        return (
            f"{report.overall_result.value}（共 {len(report.claims)} 条断言，"
            f"{verified} 条已核实，{len(report.issues)} 条核查提示）"
        )

    @staticmethod
    def _special_check_summary(payload: DeliveryPreparationInput) -> str:
        report = payload.special_check_report
        return f"{report.result.value}（{report.summary}）"
