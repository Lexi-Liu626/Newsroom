from datetime import datetime
from typing import Any

from pydantic import Field, model_validator

from app.core.utils import utc_now
from app.schemas.base import StrictModel
from app.schemas.enums import (
    AgentName,
    AgentStatus,
    ChiefDecision,
    ClaimVerificationResult,
    FactCheckOverallResult,
    PublicationStatus,
    RevisionTarget,
    SpecialCheckResult,
    SpecialCheckSeverity,
)

URL_PATTERN = r"^https?://\S+$"


class TaskRequirements(StrictModel):
    style: str = Field(default="客观新闻报道", min_length=1, max_length=100)
    target_length: int = Field(default=1500, ge=200, le=5000)
    focus: list[str] = Field(default_factory=list)


class EditorialPlan(StrictModel):
    topic_analysis: str = Field(min_length=1)
    reporting_angles: list[str] = Field(min_length=1)
    research_tasks: list[str] = Field(min_length=1)
    article_outline: list[str] = Field(min_length=1)
    verification_points: list[str] = Field(min_length=1)


class ResearchSource(StrictModel):
    """采写与核查共用的来源对象。网络来源给 url，内部资料给 document_id。"""

    source_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    url: str | None = Field(default=None, pattern=URL_PATTERN)
    document_id: str | None = Field(default=None, min_length=1)
    publisher: str | None = None
    published_at: datetime | None = None
    summary: str | None = None
    retrieved_at: datetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _locator_required(self) -> "ResearchSource":
        if not self.url and not self.document_id:
            raise ValueError("ResearchSource 需要 url 或 document_id 之一")
        return self

    @property
    def locator(self) -> str:
        if self.url:
            return self.url
        return f"file:{self.document_id}"


class ArticleContent(StrictModel):
    title: str = Field(min_length=1)
    content: str = Field(min_length=1)


class EditingReport(StrictModel):
    structure_changes: str = Field(min_length=1)
    language_changes: str = Field(min_length=1)
    content_changes: str = Field(min_length=1)


class SourceEvidence(StrictModel):
    source_id: str = Field(min_length=1)
    url: str | None = Field(default=None, pattern=URL_PATTERN)
    document_id: str | None = Field(default=None, min_length=1)
    supporting_excerpt: str = Field(min_length=1)

    @model_validator(mode="after")
    def _locator_required(self) -> "SourceEvidence":
        if not self.url and not self.document_id:
            raise ValueError("SourceEvidence 需要 url 或 document_id 之一")
        return self

    @property
    def locator(self) -> str:
        if self.url:
            return self.url
        return f"file:{self.document_id}"


class VerificationClaim(StrictModel):
    claim: str = Field(min_length=1)
    result: ClaimVerificationResult
    evidence: list[SourceEvidence] = Field(default_factory=list)
    reason: str = Field(min_length=1)

    @model_validator(mode="after")
    def _evidence_required_when_judged(self) -> "VerificationClaim":
        evidence_results = {
            ClaimVerificationResult.VERIFIED,
            ClaimVerificationResult.CONTRADICTED,
            ClaimVerificationResult.PARTIALLY_VERIFIED,
        }
        if self.result in evidence_results and not self.evidence:
            raise ValueError(f"evidence is required when claim result is {self.result}")
        return self


class FactCheckFinding(StrictModel):
    overall_result: FactCheckOverallResult
    claims: list[VerificationClaim] = Field(min_length=1)
    issues: list[str] = Field(default_factory=list)
    recommendation: ChiefDecision | None = None

    @model_validator(mode="after")
    def _result_matches_claims(self) -> "FactCheckFinding":
        if self.overall_result == FactCheckOverallResult.PASSED:
            if any(claim.result != ClaimVerificationResult.VERIFIED for claim in self.claims):
                raise ValueError("PASSED requires every claim to be VERIFIED")
        if self.overall_result == FactCheckOverallResult.PARTIAL:
            if all(claim.result == ClaimVerificationResult.VERIFIED for claim in self.claims):
                raise ValueError("PARTIAL requires at least one non-VERIFIED claim")
        if self.overall_result == FactCheckOverallResult.FAILED:
            problematic = {
                ClaimVerificationResult.CONTRADICTED,
                ClaimVerificationResult.UNVERIFIED,
            }
            if not any(claim.result in problematic for claim in self.claims):
                raise ValueError("FAILED requires at least one CONTRADICTED or UNVERIFIED claim")
        return self


class FactCheckReport(FactCheckFinding):
    report_id: str = Field(min_length=1)
    article_id: str = Field(min_length=1)
    article_version: int = Field(ge=1)
    created_at: datetime = Field(default_factory=utc_now)


class SpecialCheckIssue(StrictModel):
    category: str = Field(min_length=1)
    severity: SpecialCheckSeverity
    description: str = Field(min_length=1)
    suggestion: str | None = None


class SpecialCheckFinding(StrictModel):
    result: SpecialCheckResult
    summary: str = Field(min_length=1)
    issues: list[SpecialCheckIssue] = Field(default_factory=list)

    @model_validator(mode="after")
    def _result_matches_issues(self) -> "SpecialCheckFinding":
        blocking = any(
            issue.severity == SpecialCheckSeverity.BLOCKING for issue in self.issues
        )
        if self.result == SpecialCheckResult.BLOCKED and not blocking:
            raise ValueError("BLOCKED requires at least one BLOCKING issue")
        if self.result == SpecialCheckResult.PASSED and blocking:
            raise ValueError("PASSED must not contain BLOCKING issues")
        return self


class SpecialCheckReport(SpecialCheckFinding):
    report_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    article_id: str = Field(min_length=1)
    article_version: int = Field(ge=1)
    checked_at: datetime = Field(default_factory=utc_now)


class DeliveryPackage(StrictModel):
    package_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    article_id: str = Field(min_length=1)
    article_version: int = Field(ge=1)
    fact_check_report_id: str = Field(min_length=1)
    special_check_report_id: str = Field(min_length=1)
    source_ids: list[str] = Field(default_factory=list)
    prepared_at: datetime = Field(default_factory=utc_now)
    note: str | None = None

    # 预发布材料内容：供用户复核、导出和自行提交外部渠道，系统本身不对外发布。
    title: str | None = None
    content: str | None = None
    sources: list[ResearchSource] = Field(default_factory=list)
    fact_check_summary: str | None = None
    special_check_summary: str | None = None
    export_filename: str | None = None

    @model_validator(mode="after")
    def _material_consistency(self) -> "DeliveryPackage":
        if self.title is not None and not self.title.strip():
            raise ValueError("title must not be blank when provided")
        if self.content is not None and not self.content.strip():
            raise ValueError("content must not be blank when provided")
        if self.sources and not self.source_ids:
            self.source_ids = [source.source_id for source in self.sources]
        if self.source_ids and self.sources:
            missing = [
                source_id
                for source_id in self.source_ids
                if source_id not in {s.source_id for s in self.sources}
            ]
            if missing:
                raise ValueError(
                    "source_ids contain ids missing from sources: "
                    + ", ".join(missing[:3])
                )
        return self


class RevisionRequest(StrictModel):
    target: RevisionTarget
    reason: str = Field(min_length=1)
    requirements: list[str] = Field(min_length=1)
    related_claims: list[str] = Field(default_factory=list)


class Publication(StrictModel):
    publication_id: str | None = None
    article_id: str = Field(min_length=1)
    article_version: int = Field(ge=1)
    status: PublicationStatus = PublicationStatus.PENDING_PUBLISH
    confirmed_by: str | None = None
    confirmed_at: datetime | None = None
    published_at: datetime | None = None
    external_url: str | None = Field(default=None, pattern=URL_PATTERN)
    message: str | None = None

    @model_validator(mode="after")
    def _status_consistency(self) -> "Publication":
        if self.status == PublicationStatus.PUBLISHED and self.published_at is None:
            raise ValueError("published_at is required when status is PUBLISHED")
        if self.status == PublicationStatus.FAILED and not self.message:
            raise ValueError("message is required when status is FAILED")
        return self


class ErrorInfo(StrictModel):
    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    retryable: bool = False
    details: dict[str, Any] | None = None


class ExecutionLogEntry(StrictModel):
    log_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    agent_name: AgentName
    status: AgentStatus
    input_summary: str | None = None
    output_summary: str | None = None
    error_message: str | None = None
    started_at: datetime = Field(default_factory=utc_now)
    finished_at: datetime | None = None
