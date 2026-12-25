"""Background task execution service for the formal task API."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from app.core.config import get_settings
from app.core.errors import BusyError, ConflictError, ReportStoreNotConfigured
from app.core.utils import generate_id
from app.graph.state import NewsTaskState
from app.graph.workflow import NewsroomWorkflow, state_from_values
from app.schemas.article import ArticleRevision
from app.schemas.domain import ArticleContent, DeliveryPackage, ErrorInfo, ExecutionLogEntry
from app.schemas.enums import HumanDecision, TaskStatus, WorkflowStage
from app.services.task_service import TaskService
from app.services.report_service import ReportStore

logger = logging.getLogger(__name__)

_REVISION_DECISIONS = {HumanDecision.REQUEST_EDIT, HumanDecision.REQUEST_RESEARCH}


@dataclass
class ExecutionJob:
    task_id: str
    latest_state: NewsTaskState
    pause_requested: bool = False
    handle: asyncio.Task[None] | None = field(default=None)


class ExecutionService:
    def __init__(
        self,
        tasks: TaskService,
        *,
        workflow: NewsroomWorkflow | None = None,
        lock_ttl_seconds: int | None = None,
        reports: ReportStore | None = None,
    ) -> None:
        self._tasks = tasks
        self._workflow = workflow
        self._reports = reports
        self._lock_ttl = (
            get_settings().execution_lock_ttl_seconds
            if lock_ttl_seconds is None
            else lock_ttl_seconds
        )
        self._jobs: dict[str, ExecutionJob] = {}

    @property
    def workflow(self) -> NewsroomWorkflow:
        if self._workflow is None:
            self._workflow = NewsroomWorkflow()
        return self._workflow

    def is_running(self, task_id: str) -> bool:
        job = self._jobs.get(task_id)
        return job is not None and job.handle is not None and not job.handle.done()

    async def execute(self, task_id: str) -> NewsTaskState:
        state = await self._tasks.get_task(task_id)
        if state.paused:
            raise ConflictError("任务已暂停，请先恢复")
        if state.task_status == TaskStatus.RUNNING:
            raise ConflictError("任务正在执行")
        if state.task_status != TaskStatus.CREATED:
            raise ConflictError(f"任务状态 {state.task_status} 不允许执行")
        await self._ensure_idle(task_id)
        token = await self._acquire(task_id)
        state.task_status = TaskStatus.RUNNING
        state.current_stage = WorkflowStage.CHIEF_PLANNING
        state.paused = False
        state.error = None
        state.touch()
        await self._tasks.save_state(state)
        self._start_job(
            state, token, lambda: self.workflow.stream(state)
        )
        return state

    async def pause(self, task_id: str) -> NewsTaskState:
        state = await self._tasks.get_task(task_id)
        if state.task_status not in {TaskStatus.CREATED, TaskStatus.RUNNING}:
            raise ConflictError(f"任务状态 {state.task_status} 不允许暂停")
        if state.paused:
            return state

        job = self._jobs.get(task_id)
        if job is not None and job.handle is not None and not job.handle.done():
            job.pause_requested = True
            latest = job.latest_state
            latest.paused = True
            latest.touch()
            await self._tasks.save_state(latest)
            return latest

        if state.task_status != TaskStatus.CREATED:
            raise ConflictError("任务当前未在执行，无法暂停")
        state.paused = True
        state.touch()
        await self._tasks.save_state(state)
        return state

    async def resume(self, task_id: str) -> NewsTaskState:
        state = await self._tasks.get_task(task_id)
        await self._ensure_idle(task_id, wait=True)
        if not state.paused:
            raise ConflictError("任务未处于暂停状态")

        if state.task_status == TaskStatus.CREATED:
            state.paused = False
            await self._tasks.save_state(state)
            return await self.execute(task_id)

        if state.task_status == TaskStatus.RUNNING:
            if not await self.workflow.has_next_step(task_id):
                raise ConflictError("任务没有可恢复的执行检查点")
            token = await self._acquire(task_id)
            state.paused = False
            state.task_status = TaskStatus.RUNNING
            state.touch()
            await self._tasks.save_state(state)
            self._start_job(
                state,
                token,
                lambda: self.workflow.stream_continue(task_id),
            )
            return state

        raise ConflictError(f"任务状态 {state.task_status} 不允许恢复")

    async def submit_human_review(
        self,
        task_id: str,
        *,
        decision: HumanDecision,
        comments: str | None = None,
        revision_reason: str | None = None,
        revision_requirements: list[str] | None = None,
    ) -> NewsTaskState:
        await self._tasks.get_task(task_id)
        await self._ensure_idle(task_id, wait=True)

        payload: dict[str, Any] = {"decision": decision.value}
        if comments:
            payload["comments"] = comments
        if decision in _REVISION_DECISIONS:
            payload["revision_reason"] = (revision_reason or "").strip()
            payload["revision_requirements"] = [
                item.strip() for item in (revision_requirements or []) if item.strip()
            ]

        token = await self._acquire(task_id)
        started = False
        try:
            state = await self._tasks.get_task(task_id)
            if state.task_status != TaskStatus.HUMAN_REVIEW:
                raise ConflictError("当前任务不在待人工处理状态")
            if not await self.workflow.has_pending_interrupt(task_id):
                raise ConflictError("任务当前不在等待人工输入")
            state.task_status = TaskStatus.RUNNING
            state.paused = False
            state.touch()
            await self._tasks.save_state(state)
            self._start_job(
                state,
                token,
                lambda: self.workflow.stream_continue(task_id, payload),
            )
            started = True
            return state
        finally:
            if not started:
                await self._tasks.release_lock(task_id, token)

    async def submit_manual_edit(
        self,
        task_id: str,
        *,
        article: ArticleContent,
        version: int | None = None,
        base_version: int | None = None,
        change_summary: str = "人工编辑",
    ) -> NewsTaskState:
        await self._tasks.get_task(task_id)
        await self._ensure_idle(task_id, wait=True)
        # A competing edit can acquire the persistent lock before its job is
        # registered locally. Retry briefly, then re-read under the lock so a
        # stale base version becomes a conflict rather than a transient busy.
        for attempt in range(500):
            try:
                token = await self._acquire(task_id)
                break
            except BusyError:
                latest = await self._tasks.get_task(task_id)
                if base_version is not None and base_version != (latest.article_version or 0):
                    raise ConflictError("稿件版本已更新，请刷新后重试") from None
                if attempt == 499:
                    raise
                await asyncio.sleep(0.01)
        started = False
        try:
            # Re-read after acquiring the same lock used by background jobs.
            state = await self._tasks.get_task(task_id)
            if state.task_status not in {TaskStatus.HUMAN_REVIEW, TaskStatus.PENDING_REVIEW}:
                raise ConflictError("当前任务不在可编辑环节")
            current_version = state.article_version or 0
            if base_version is not None and base_version != current_version:
                raise ConflictError("稿件版本已更新，请刷新后重试")
            # Keep C's service-level version argument compatible; HTTP callers
            # supply only base_version and the server chooses the next version.
            if version is not None and version <= current_version:
                raise ConflictError(f"新版本号必须大于当前版本 {current_version}")
            if version is not None and version != current_version + 1:
                raise ConflictError("新版本号必须连续递增")
            if version is None and base_version is None:
                raise ConflictError("必须提供编辑基准版本")

            state.edited_article = article
            state.editor_source_issues = []
            state.article_id = state.article_id or generate_id("ART")
            state.article_version = current_version + 1
            state.article_revision = ArticleRevision(
                editor_name="human", change_summary=change_summary
            )
            state.fact_check_report = None
            state.special_check_report = None
            state.chief_decision = None
            state.review_comments = None
            state.human_decision = None
            state.revision_request = None
            state.delivery_package = None
            state.task_status = TaskStatus.RUNNING
            state.current_stage = WorkflowStage.FACT_CHECK
            state.paused = False
            state.error = None
            state.touch()
            # The store appends the snapshot and updates state in one transaction.
            await self._tasks.save_state(state)

            values = state.model_dump(mode="json")
            self._start_job(
                state,
                token,
                lambda: self.workflow.stream_recheck(task_id, values),
            )
            started = True
            return state
        finally:
            if not started:
                await self._tasks.release_lock(task_id, token)

    async def recover_stale_tasks(self) -> int:
        """Fail tasks left RUNNING by a previous process; checkpoints are in-memory."""
        recovered = 0
        for state in await self._tasks.list_all():
            if state.task_status != TaskStatus.RUNNING or self.is_running(state.task_id):
                continue
            state.task_status = TaskStatus.FAILED
            state.current_stage = WorkflowStage.ERROR
            state.paused = False
            state.error = ErrorInfo(
                code="WORKER_RESTARTED",
                message="服务重启后执行检查点已丢失，任务已停止",
            )
            state.touch()
            await self._tasks.save_state(state)
            recovered += 1
        return recovered

    async def get_delivery(self, task_id: str) -> DeliveryPackage:
        state = await self._tasks.get_task(task_id)
        if state.delivery_package is None:
            raise ConflictError("交付材料尚未生成")
        return state.delivery_package

    async def confirm_delivery(self, task_id: str, *, confirmed: bool) -> NewsTaskState:
        await self._tasks.get_task(task_id)
        await self._ensure_idle(task_id, wait=True)
        token = await self._acquire(task_id)
        try:
            state = await self._tasks.get_task(task_id)
            if state.task_status != TaskStatus.PENDING_REVIEW:
                raise ConflictError("当前任务不在待复核环节")
            if not confirmed:
                return state
            state.task_status = TaskStatus.DELIVERED
            state.current_stage = WorkflowStage.DELIVERED
            state.touch()
            await self._tasks.save_state(state)
            return state
        finally:
            await self._tasks.release_lock(task_id, token)

    async def list_events(self, task_id: str) -> list[ExecutionLogEntry]:
        return await self._tasks.list_events(task_id)

    def _start_job(
        self,
        state: NewsTaskState,
        token: str,
        stream_factory,
    ) -> None:
        job = ExecutionJob(task_id=state.task_id, latest_state=state)
        self._jobs[state.task_id] = job
        job.handle = asyncio.create_task(
            self._run_job(job, token, stream_factory)
        )

    async def _run_job(
        self,
        job: ExecutionJob,
        token: str,
        stream_factory,
    ) -> None:
        latest = job.latest_state
        fingerprint = self._fingerprint(latest)
        try:
            stream: AsyncIterator[dict[str, Any]] = stream_factory()
            first = True
            async for chunk in stream:
                if first:
                    first = False
                    continue
                latest = state_from_values(chunk)
                if job.pause_requested:
                    latest.paused = True
                current = self._fingerprint(latest)
                if current != fingerprint:
                    latest.touch()
                    await self._tasks.save_state(latest)
                    await self._persist_reports(latest)
                    fingerprint = current
                job.latest_state = latest
                if "__interrupt__" in chunk:
                    break
                if job.pause_requested:
                    latest.paused = True
                    latest.touch()
                    await self._tasks.save_state(latest)
                    await self._persist_reports(latest)
                    break
        except Exception as exc:
            logger.exception("workflow execution crashed task_id=%s", job.task_id)
            failed = job.latest_state
            failed.task_status = TaskStatus.FAILED
            failed.current_stage = WorkflowStage.ERROR
            failed.error = ErrorInfo(
                code="RUNTIME_ERROR",
                message=f"{type(exc).__name__}: {exc}",
            )
            failed.paused = False
            failed.touch()
            await self._tasks.save_state(failed)
        finally:
            try:
                latest = job.latest_state
                if (
                    latest.paused
                    and latest.task_status
                    not in {TaskStatus.CREATED, TaskStatus.RUNNING}
                ):
                    latest.paused = False
                    latest.touch()
                    await self._tasks.save_state(latest)
                await self._persist_reports(latest)
            finally:
                try:
                    await self._tasks.release_lock(job.task_id, token)
                finally:
                    if self._jobs.get(job.task_id) is job:
                        self._jobs.pop(job.task_id, None)

    async def _persist_reports(self, state: NewsTaskState) -> None:
        """把本次运行产生的核查 / 专项检查报告落库；失败不影响主流程。"""

        if self._reports is None:
            return
        try:
            if state.fact_check_report is not None:
                await self._reports.save_fact_check(
                    state.task_id, state.fact_check_report
                )
            if state.special_check_report is not None:
                await self._reports.save_special_check(
                    state.task_id, state.special_check_report
                )
        except Exception:
            logger.exception(
                "failed to persist reports task_id=%s", state.task_id
            )

    async def list_fact_check_reports(
        self, task_id: str, *, version: int | None = None
    ):
        if self._reports is None:
            raise ReportStoreNotConfigured()
        # 任务必须存在，避免查询到脏数据。
        await self._tasks.get_task(task_id)
        return await self._reports.list_fact_check(task_id, version=version)

    async def list_special_check_reports(
        self, task_id: str, *, version: int | None = None
    ):
        if self._reports is None:
            raise ReportStoreNotConfigured()
        await self._tasks.get_task(task_id)
        return await self._reports.list_special_check(task_id, version=version)

    @staticmethod
    def _fingerprint(state: NewsTaskState) -> tuple[Any, ...]:
        return (
            len(state.execution_logs),
            state.task_status,
            state.current_stage,
            state.paused,
        )

    async def _ensure_idle(self, task_id: str, *, wait: bool = False) -> None:
        job = self._jobs.get(task_id)
        if job is None:
            return
        handle = job.handle
        if handle is not None and not handle.done():
            if not wait:
                raise BusyError("任务正在执行，请稍后重试")
            try:
                await asyncio.wait_for(asyncio.shield(handle), timeout=5)
            except TimeoutError:
                raise BusyError("任务正在执行，请稍后重试") from None
        self._jobs.pop(task_id, None)

    async def _acquire(self, task_id: str) -> str:
        token = generate_id("LOCK")
        acquired = await self._tasks.try_acquire_lock(
            task_id, token, ttl_seconds=self._lock_ttl
        )
        if not acquired:
            raise BusyError("任务正在执行，请稍后重试")
        return token
