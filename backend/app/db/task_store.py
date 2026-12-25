from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.errors import ConflictError
from app.core.utils import utc_now
from app.graph.state import NewsTaskState
from app.models.article_version import ArticleVersionRecord
from app.models.execution_event import ExecutionEventRecord
from app.models.task import TaskRecord
from app.schemas.article import ArticleVersion
from app.schemas.domain import ExecutionLogEntry
from app.services.article_history import (
    ensure_same_article,
    ensure_version_progress,
    snapshot_article,
)


class SqlTaskStore:
    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        self._session_factory = session_factory

    async def add(self, task: NewsTaskState, *, user_id: int | None = None) -> None:
        async with self._session_factory() as session:
            async with session.begin():
                record = TaskRecord.from_state(task)
                record.user_id = user_id
                session.add(record)
                await self._sync_article_version(session, task)
                await self._sync_events(session, task)

    async def get(self, task_id: str) -> NewsTaskState | None:
        async with self._session_factory() as session:
            record = await session.get(TaskRecord, task_id)
            return record.to_state() if record is not None else None

    async def update(self, task: NewsTaskState) -> None:
        try:
            async with self._session_factory() as session:
                async with session.begin():
                    record = await session.get(TaskRecord, task.task_id)
                    if record is None:
                        raise KeyError(task.task_id)
                    previous = record.to_state()
                    ensure_version_progress(previous, task)
                    # Archive a legacy current snapshot before replacing it.
                    await self._sync_article_version(session, previous)
                    await self._sync_article_version(session, task)
                    record.apply_state(task)
                    await self._sync_events(session, task)
        except IntegrityError as exc:
            raise ConflictError("稿件版本保存冲突，请刷新后重试") from exc

    async def list_article_versions(self, task_id: str) -> list[ArticleVersion]:
        async with self._session_factory() as session:
            records = await session.scalars(
                select(ArticleVersionRecord)
                .where(ArticleVersionRecord.task_id == task_id)
                .order_by(ArticleVersionRecord.version_number)
            )
            return [record.to_version() for record in records]

    async def get_article_version(
        self, task_id: str, version: int
    ) -> ArticleVersion | None:
        async with self._session_factory() as session:
            record = await session.scalar(
                select(ArticleVersionRecord).where(
                    ArticleVersionRecord.task_id == task_id,
                    ArticleVersionRecord.version_number == version,
                )
            )
            return record.to_version() if record else None

    async def backfill_article_versions(self) -> None:
        """Preserve only the current text available in pre-versioning databases."""
        async with self._session_factory() as session:
            async with session.begin():
                records = (await session.scalars(select(TaskRecord))).all()
                for record in records:
                    await self._sync_article_version(session, record.to_state())

    async def _sync_article_version(
        self, session: AsyncSession, task: NewsTaskState
    ) -> None:
        snapshot = snapshot_article(task)
        if snapshot is None:
            return
        existing = await session.scalar(
            select(ArticleVersionRecord).where(
                ArticleVersionRecord.article_id == snapshot.article_id,
                ArticleVersionRecord.version_number == snapshot.version_number,
            )
        )
        if existing is not None:
            ensure_same_article(existing.to_version(), snapshot)
        else:
            session.add(ArticleVersionRecord.from_version(snapshot))

    async def owner_id(self, task_id: str) -> int | None:
        async with self._session_factory() as session:
            return await session.scalar(select(TaskRecord.user_id).where(TaskRecord.task_id == task_id))

    async def list_all(self, *, user_id: int | None = None) -> list[NewsTaskState]:
        async with self._session_factory() as session:
            query = select(TaskRecord)
            if user_id is not None:
                query = query.where(TaskRecord.user_id == user_id)
            records = (await session.scalars(query)).all()
            return [record.to_state() for record in records]

    async def add_event(self, task_id: str, entry: ExecutionLogEntry) -> None:
        async with self._session_factory() as session:
            async with session.begin():
                seq = await self._next_seq(session, task_id)
                session.add(ExecutionEventRecord.from_log(task_id, seq, entry))

    async def list_events(self, task_id: str) -> list[ExecutionLogEntry]:
        async with self._session_factory() as session:
            records = (
                await session.scalars(
                    select(ExecutionEventRecord)
                    .where(ExecutionEventRecord.task_id == task_id)
                    .order_by(ExecutionEventRecord.seq)
                )
            ).all()
            return [record.to_log() for record in records]

    async def try_acquire_lock(
        self, task_id: str, token: str, *, ttl_seconds: int = 60
    ) -> bool:
        now = utc_now()
        async with self._session_factory() as session:
            async with session.begin():
                result = await session.execute(
                    update(TaskRecord)
                    .where(
                        TaskRecord.task_id == task_id,
                        or_(
                            TaskRecord.execution_lock.is_(None),
                            TaskRecord.lock_expires_at < now,
                        ),
                    )
                    .values(
                        execution_lock=token,
                        lock_expires_at=now + timedelta(seconds=ttl_seconds),
                    )
                )
                return result.rowcount == 1

    async def release_lock(self, task_id: str, token: str) -> None:
        async with self._session_factory() as session:
            async with session.begin():
                await session.execute(
                    update(TaskRecord)
                    .where(
                        TaskRecord.task_id == task_id,
                        TaskRecord.execution_lock == token,
                    )
                    .values(execution_lock=None, lock_expires_at=None)
                )

    async def _sync_events(
        self, session: AsyncSession, task: NewsTaskState
    ) -> None:
        if not task.execution_logs:
            return
        existing = set(
            (
                await session.scalars(
                    select(ExecutionEventRecord.event_id).where(
                        ExecutionEventRecord.task_id == task.task_id
                    )
                )
            ).all()
        )
        seq = await self._next_seq(session, task.task_id) - 1
        for entry in task.execution_logs:
            if entry.log_id in existing:
                continue
            seq += 1
            session.add(
                ExecutionEventRecord.from_log(task.task_id, seq, entry)
            )
            existing.add(entry.log_id)

    async def _next_seq(self, session: AsyncSession, task_id: str) -> int:
        current = await session.scalar(
            select(func.max(ExecutionEventRecord.seq)).where(
                ExecutionEventRecord.task_id == task_id
            )
        )
        return (current or 0) + 1
