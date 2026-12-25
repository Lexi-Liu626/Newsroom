import asyncio
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.errors import ConflictError
from app.db.session import dispose_db, init_db
from app.db.task_store import SqlTaskStore
from app.graph.nodes import create_default_agents
from app.graph.state import NewsTaskState
from app.graph.workflow import NewsroomWorkflow
from app.models.article_version import ArticleVersionRecord
from app.models.task import TaskRecord
from app.schemas.domain import ArticleContent
from app.schemas.enums import TaskStatus
from app.services.execution_service import ExecutionService
from app.services.task_service import TaskService
from app.services.task_store import InMemoryTaskStore
from tests.fakes import FakeLLM, FakeSearch, make_hit
from tests.test_execution_service import (
    APPROVE, DRAFT, EDIT, EXTRACT, HAPPY_RESPONSES, REQUEST_EDIT, VERIFY,
    SlowLLM, create_task, wait_for_status,
)
from tests.test_workflow import REQUEST_RESEARCH, QUERIES


@pytest.fixture(params=["memory", "sql"])
def open_store(request, tmp_path):
    @asynccontextmanager
    async def opened():
        if request.param == "memory":
            yield InMemoryTaskStore()
        else:
            factory = await init_db(f"sqlite+aiosqlite:///{tmp_path / 'history.db'}")
            try:
                yield SqlTaskStore(factory)
            finally:
                await dispose_db()
    return opened


def make_execution(store, responses, *, slow=False):
    tasks = TaskService(store)
    llm = SlowLLM(responses) if slow else FakeLLM(responses)
    workflow = NewsroomWorkflow(agents=create_default_agents(
        llm=llm, search=FakeSearch(default=[make_hit()])
    ))
    return tasks, ExecutionService(tasks, workflow=workflow), llm


async def finish(service, tasks, task_id):
    state = await wait_for_status(tasks, task_id, TaskStatus.PENDING_REVIEW)
    for _ in range(500):
        if not service.is_running(task_id):
            return state
        await asyncio.sleep(0.01)
    raise AssertionError("background job did not release its lock")


@pytest.mark.parametrize("revision", ["none", "edit", "research"])
def test_automatic_versions_preserve_every_draft(open_store, revision):
    async def scenario():
        responses = list(HAPPY_RESPONSES)
        expected_actors = ["reporter", "editor"]
        if revision == "edit":
            responses = [*HAPPY_RESPONSES[:-1], REQUEST_EDIT, EDIT, EXTRACT, VERIFY, APPROVE]
            expected_actors.append("editor")
        elif revision == "research":
            responses = [
                *HAPPY_RESPONSES[:-1], REQUEST_RESEARCH, QUERIES,
                {**DRAFT, "title": "补采后的新初稿"}, EDIT, EXTRACT, VERIFY, APPROVE,
            ]
            expected_actors.extend(["reporter", "editor"])
        async with open_store() as store:
            tasks, service, _ = make_execution(store, responses)
            task = await create_task(tasks)
            await service.execute(task.task_id)
            state = await finish(service, tasks, task.task_id)
            versions = await tasks.list_article_versions(task.task_id)
            assert [v.version_number for v in versions] == list(range(1, len(versions) + 1))
            assert [v.editor_name for v in versions] == expected_actors
            assert versions[0].content == DRAFT["content"]
            assert versions[1].content == EDIT["content"]
            assert len({v.article_id for v in versions}) == 1
            assert all(v.change_summary and v.created_at.tzinfo for v in versions)
            assert state.delivery_package.article_version == len(versions)
            assert state.fact_check_report.article_version == len(versions)
            if revision == "research":
                assert versions[2].title == "补采后的新初稿"
    asyncio.run(scenario())


def test_manual_edit_preserves_old_text_and_saves_metadata(open_store):
    async def scenario():
        async with open_store() as store:
            tasks, service, llm = make_execution(store, [*HAPPY_RESPONSES, EXTRACT, VERIFY, APPROVE])
            task = await create_task(tasks)
            await service.execute(task.task_id)
            await finish(service, tasks, task.task_id)
            before = await tasks.list_article_versions(task.task_id)
            started = await service.submit_manual_edit(
                task.task_id, base_version=2,
                article=ArticleContent(title="人工修订", content="第一段。\n\n第二段。  "),
                change_summary="纠正日期并调整段落",
            )
            assert started.article_version == 3
            assert started.fact_check_report is None
            assert started.special_check_report is None
            assert started.delivery_package is None
            assert started.chief_decision is None
            final = await finish(service, tasks, task.task_id)
            versions = await tasks.list_article_versions(task.task_id)
            assert versions[:2] == before
            assert versions[2].editor_name == "human"
            assert versions[2].change_summary == "纠正日期并调整段落"
            assert versions[2].content == "第一段。\n\n第二段。  "
            assert final.fact_check_report.article_version == 3
            assert final.special_check_report.article_version == 3
            assert final.delivery_package.article_version == 3
            # Rechecking calls only extract, verify and chief review, no writer.
            assert len(llm.calls) == len(HAPPY_RESPONSES) + 3
    asyncio.run(scenario())


def test_overwrite_and_regression_roll_back_task_and_history(open_store):
    async def scenario():
        async with open_store() as store:
            tasks, service, _ = make_execution(store, HAPPY_RESPONSES)
            task = await create_task(tasks)
            await service.execute(task.task_id)
            await finish(service, tasks, task.task_id)
            before = await tasks.get_task(task.task_id)
            history = await tasks.list_article_versions(task.task_id)
            changed = before.model_copy(deep=True)
            changed.edited_article.content = "试图覆盖已审核的同一版本"
            with pytest.raises(ConflictError, match="不可覆盖"):
                await tasks.save_state(changed)
            regressed = before.model_copy(deep=True)
            regressed.article_version = 1
            with pytest.raises(ConflictError, match="版本已更新"):
                await tasks.save_state(regressed)
            assert await tasks.get_task(task.task_id) == before
            assert await tasks.list_article_versions(task.task_id) == history
            before.touch()
            await tasks.save_state(before)
            assert await tasks.list_article_versions(task.task_id) == history
    asyncio.run(scenario())


def test_concurrent_edit_and_stale_retry_create_only_one_version(open_store):
    async def scenario():
        async with open_store() as store:
            tasks, service, _ = make_execution(
                store, [*HAPPY_RESPONSES, EXTRACT, VERIFY, APPROVE], slow=True
            )
            task = await create_task(tasks)
            await service.execute(task.task_id)
            await finish(service, tasks, task.task_id)

            async def edit(title):
                return await service.submit_manual_edit(
                    task.task_id, base_version=2,
                    article=ArticleContent(title=title, content="并发编辑正文"),
                )
            results = await asyncio.gather(edit("甲"), edit("乙"), return_exceptions=True)
            assert sum(isinstance(r, NewsTaskState) for r in results) == 1
            assert sum(isinstance(r, ConflictError) for r in results) == 1
            await finish(service, tasks, task.task_id)
            with pytest.raises(ConflictError, match="版本已更新"):
                await edit("过期页面")
            assert len(await tasks.list_article_versions(task.task_id)) == 3
            assert await tasks.try_acquire_lock(task.task_id, "after-conflict")
            await tasks.release_lock(task.task_id, "after-conflict")
    asyncio.run(scenario())


def test_failed_manual_save_releases_lock_without_starting_recheck(open_store, monkeypatch):
    async def scenario():
        async with open_store() as store:
            tasks, service, llm = make_execution(store, HAPPY_RESPONSES)
            task = await create_task(tasks)
            await service.execute(task.task_id)
            before = await finish(service, tasks, task.task_id)
            async def broken_update(state):
                raise RuntimeError("模拟数据库写入失败")
            async def broken_event_sync(session, state):
                # Flush the new version and task update before forcing rollback.
                await session.flush()
                raise RuntimeError("模拟数据库写入失败")
            with monkeypatch.context() as patch:
                if isinstance(store, SqlTaskStore):
                    patch.setattr(store, "_sync_events", broken_event_sync)
                else:
                    patch.setattr(store, "update", broken_update)
                with pytest.raises(RuntimeError, match="模拟数据库"):
                    await service.submit_manual_edit(
                        task.task_id, base_version=2,
                        article=ArticleContent(title="不会保存", content="正文"),
                    )
            assert not service.is_running(task.task_id)
            assert len(llm.calls) == len(HAPPY_RESPONSES)
            assert await tasks.get_task(task.task_id) == before
            assert len(await tasks.list_article_versions(task.task_id)) == 2
            assert await tasks.try_acquire_lock(task.task_id, "after-failure")
            await tasks.release_lock(task.task_id, "after-failure")
    asyncio.run(scenario())


def test_sql_history_survives_restart_and_database_rejects_duplicate(tmp_path):
    async def scenario():
        url = f"sqlite+aiosqlite:///{tmp_path / 'restart.db'}"
        factory = await init_db(url)
        try:
            tasks, service, _ = make_execution(SqlTaskStore(factory), HAPPY_RESPONSES)
            task = await create_task(tasks)
            await service.execute(task.task_id)
            await finish(service, tasks, task.task_id)
            history = await tasks.list_article_versions(task.task_id)
            async with factory() as session:
                with pytest.raises(IntegrityError):
                    async with session.begin():
                        session.add(ArticleVersionRecord.from_version(history[0]))
                        await session.flush()
            await dispose_db()
            factory = await init_db(url)
            restarted = TaskService(SqlTaskStore(factory))
            assert await restarted.list_article_versions(task.task_id) == history
        finally:
            await dispose_db()
    asyncio.run(scenario())


def test_sql_startup_backfills_only_available_legacy_version(tmp_path):
    async def scenario():
        url = f"sqlite+aiosqlite:///{tmp_path / 'legacy.db'}"
        factory = await init_db(url)
        try:
            state = NewsTaskState(
                task_id="OLD_TASK", topic="旧任务", article_id="OLD_ARTICLE",
                article_version=5, edited_article=ArticleContent(title="旧标题", content="旧正文"),
            )
            async with factory() as session:
                async with session.begin():
                    session.add(TaskRecord.from_state(state))
            await dispose_db()
            factory = await init_db(url)
            store = SqlTaskStore(factory)
            versions = await store.list_article_versions("OLD_TASK")
            assert [v.version_number for v in versions] == [5]
            assert versions[0].editor_name == "unknown"
            assert versions[0].content == "旧正文"
            async with factory() as session:
                rows = (await session.scalars(select(ArticleVersionRecord))).all()
                assert len(rows) == 1
        finally:
            await dispose_db()
    asyncio.run(scenario())
