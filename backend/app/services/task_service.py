from app.core.errors import BusyError, ConflictError, NotFoundError
from app.core.utils import generate_id
from app.graph.state import NewsTaskState
from app.schemas.article import ArticleVersion
from app.schemas.domain import ExecutionLogEntry, TaskRequirements
from app.schemas.enums import TaskStatus, WorkflowStage
from app.services.task_store import TaskStore


class TaskService:
    def __init__(self, store: TaskStore) -> None:
        self._store = store

    async def create_task(
        self,
        *,
        topic: str,
        description: str,
        requirements: TaskRequirements,
        user_id: int | None = None,
    ) -> NewsTaskState:
        state = NewsTaskState(
            task_id=generate_id("TASK"),
            topic=topic,
            description=description,
            requirements=requirements,
        )
        await self._store.add(state, user_id=user_id)
        return state

    async def owner_id(self, task_id: str) -> int | None:
        return await self._store.owner_id(task_id)

    async def get_task(self, task_id: str) -> NewsTaskState:
        state = await self._store.get(task_id)
        if state is None:
            raise NotFoundError(f"任务不存在: {task_id}")
        return state

    async def list_tasks(
        self,
        *,
        status: TaskStatus | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
        user_id: int | None = None,
    ) -> tuple[list[NewsTaskState], int]:
        tasks = await self._store.list_all(user_id=user_id)
        if status is not None:
            tasks = [task for task in tasks if task.task_status == status]
        if keyword:
            needle = keyword.strip().lower()
            tasks = [
                task
                for task in tasks
                if needle in task.topic.lower() or needle in task.description.lower()
            ]
        tasks.sort(key=lambda task: (task.created_at, task.task_id), reverse=True)
        total = len(tasks)
        start = (page - 1) * page_size
        return tasks[start : start + page_size], total

    async def cancel_task(self, task_id: str) -> NewsTaskState:
        await self.get_task(task_id)
        token = generate_id("CANCEL")
        if not await self.try_acquire_lock(task_id, token):
            raise BusyError("任务正在执行，请稍后终止")
        try:
            state = await self.get_task(task_id)
            if state.task_status in {TaskStatus.DELIVERED, TaskStatus.TERMINATED}:
                raise ConflictError(f"任务状态 {state.task_status} 不允许终止")
            state.task_status = TaskStatus.TERMINATED
            state.current_stage = WorkflowStage.TERMINATED
            state.touch()
            await self._store.update(state)
            return state
        finally:
            await self.release_lock(task_id, token)

    async def list_events(self, task_id: str) -> list[ExecutionLogEntry]:
        await self.get_task(task_id)
        return await self._store.list_events(task_id)

    async def list_all(self) -> list[NewsTaskState]:
        return await self._store.list_all()

    async def save_state(self, state: NewsTaskState) -> None:
        await self._store.update(state)

    async def list_article_versions(self, task_id: str) -> list[ArticleVersion]:
        await self.get_task(task_id)
        return await self._store.list_article_versions(task_id)

    async def get_article_version(self, task_id: str, version: int) -> ArticleVersion:
        await self.get_task(task_id)
        snapshot = await self._store.get_article_version(task_id, version)
        if snapshot is None:
            raise NotFoundError(f"稿件版本不存在: {version}")
        return snapshot

    async def try_acquire_lock(
        self, task_id: str, token: str, *, ttl_seconds: int = 60
    ) -> bool:
        return await self._store.try_acquire_lock(
            task_id, token, ttl_seconds=ttl_seconds
        )

    async def release_lock(self, task_id: str, token: str) -> None:
        await self._store.release_lock(task_id, token)
