"""B-01/02/05/06 regression tests; all model/search calls use local fakes."""

import asyncio
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.agents.chief_editor import ChiefReviewAgent
from app.agents.contracts import EditorInput, ReporterInput
from app.agents.editor import EditorAgent
from app.agents.reporter import (
    MAX_QUERIES,
    MAX_SOURCES,
    SEARCH_CONCURRENCY,
    ReporterAgent,
)
from app.graph.nodes import create_default_agents
from app.graph.workflow import NewsroomWorkflow
from app.main import create_app
from app.schemas.domain import RevisionRequest
from app.schemas.enums import AgentStatus, ChiefDecision, RevisionTarget
from app.services.task_store import InMemoryTaskStore
from app.tools.search import SearchHit
from tests.fakes import (
    FakeLLM,
    FakeSearch,
    make_article,
    make_hit,
    make_plan,
    make_requirements,
    make_source,
)
from tests.test_agents_chief_review import (
    APPROVE as CHIEF_APPROVE,
    HUMAN_REVIEW as CHIEF_HUMAN,
    REQUEST_EDIT as CHIEF_EDIT,
    REQUEST_RESEARCH as CHIEF_RESEARCH,
    make_input as chief_input,
)
from tests.test_agents_editor import EDITOR_RESPONSE
from tests.test_agents_reporter import DRAFT_RESPONSE
from tests.test_api_articles import EDIT_REQUEST, ready_task, wait_idle
from tests.test_api_execution import API, make_client, wait_for_status
from tests.test_execution_service import (
    APPROVE,
    DRAFT,
    EDIT,
    EXTRACT,
    HUMAN_REVIEW,
    PLAN,
    QUERIES,
    VERIFY,
)


@pytest.mark.parametrize("old_count", [0, 12, 15])
def test_reporter_keeps_old_sources_and_can_add_twelve_per_round(old_count):
    existing = [
        make_source(f"SRC_{i:04d}", url=f"https://old.example.com/{i}")
        for i in range(1, old_count + 1)
    ]
    queries = [f"补采{i}" for i in range(MAX_QUERIES)]
    search = FakeSearch({
        query: [make_hit(url=f"https://new.example.com/{i}/{j}") for j in range(4)]
        for i, query in enumerate(queries)
    })
    llm = FakeLLM([{"queries": queries}, DRAFT_RESPONSE])
    output = asyncio.run(ReporterAgent(llm=llm, search=search).run(ReporterInput(
        task_id="B_REPORTER", editorial_plan=make_plan(), existing_sources=existing,
    )))
    assert output.status == AgentStatus.COMPLETED
    assert output.sources[:old_count] == existing
    assert len(output.sources) == old_count + MAX_SOURCES
    assert output.sources[old_count].source_id == f"SRC_{old_count + 1:04d}"
    assert len({s.source_id for s in output.sources}) == len(output.sources)
    assert len({s.url for s in output.sources}) == len(output.sources)


def test_reporter_uses_injected_d_search_contract_with_bounded_queries_and_concurrency():
    published = datetime(2026, 12, 18, 9, tzinfo=timezone.utc)

    class DSearchAdapter:
        def __init__(self):
            self.calls = []
            self.active = 0
            self.peak = 0

        async def search(self, query: str, max_results: int = 5) -> list[SearchHit]:
            self.calls.append((query, max_results))
            self.active += 1
            self.peak = max(self.peak, self.active)
            try:
                await asyncio.sleep(0.001)
                return [SearchHit(
                    title="D 提供的资料", url="https://d.example.com/item/",
                    summary="D 提供的事实摘要", published_at=published,
                )]
            finally:
                self.active -= 1

    adapter = DSearchAdapter()
    llm = FakeLLM([
        {"queries": ["  查询0  ", "查询0", " "] + [f"查询{i}" for i in range(1, 20)]},
        DRAFT_RESPONSE,
    ])
    output = asyncio.run(ReporterAgent(llm=llm, search=adapter).run(ReporterInput(
        task_id="B_D_SEARCH", editorial_plan=make_plan(), requirements=make_requirements(),
    )))
    assert output.status == AgentStatus.COMPLETED
    assert len(adapter.calls) == MAX_QUERIES
    assert all(max_results == 4 for _, max_results in adapter.calls)
    assert 1 < adapter.peak <= SEARCH_CONCURRENCY
    assert len(output.sources) == 1
    assert output.sources[0].published_at == published
    prompt = llm.calls[1]["user"]
    assert "D 提供的事实摘要" in prompt
    assert published.isoformat() in prompt
    assert "客观新闻报道" in prompt


def test_reporter_deduplicates_old_url_without_reassigning_its_id():
    old = make_source("SRC_0012", url="https://old.example.com/item")
    llm = FakeLLM([QUERIES, DRAFT_RESPONSE])
    search = FakeSearch(default=[
        make_hit(url="https://OLD.example.com/item/#section"),
        make_hit(url="https://new.example.com/item"),
    ])
    output = asyncio.run(ReporterAgent(llm=llm, search=search).run(ReporterInput(
        task_id="B_DEDUPE", editorial_plan=make_plan(), existing_sources=[old],
        previous_draft=make_article(content="上一版正文"),
        revision_request=RevisionRequest(
            target=RevisionTarget.REPORTER, reason="资料不足", requirements=["补充新案例"],
        ),
    )))
    assert output.status == AgentStatus.COMPLETED
    assert output.sources[0] == old
    assert [s.source_id for s in output.sources] == ["SRC_0012", "SRC_0013"]
    assert "补充新案例" in llm.calls[0]["user"]
    assert "上一版正文" in llm.calls[1]["user"]


def test_reporter_rejects_editor_revision_before_calling_external_interfaces():
    llm, search = FakeLLM([]), FakeSearch()
    output = asyncio.run(ReporterAgent(llm=llm, search=search).run(ReporterInput(
        task_id="B_WRONG_TARGET", editorial_plan=make_plan(),
        revision_request=RevisionRequest(
            target=RevisionTarget.EDITOR, reason="措辞问题", requirements=["精简表达"],
        ),
    )))
    assert output.status == AgentStatus.FAILED
    assert output.error.code == "INVALID_REVISION_TARGET"
    assert not llm.calls and not search.queries


@pytest.mark.parametrize("sources, content, expected", [
    ([], "原始正文。  \n", "没有可用资料来源"),
    ([make_source(summary="  ")], "原始正文", "缺少资料摘要"),
    ([make_source()], "未知引用 [SRC_9999]", "SRC_9999"),
])
def test_editor_returns_source_gaps_and_preserves_draft_without_calling_llm(
    sources, content, expected,
):
    draft = make_article(content=content)
    llm = FakeLLM([])
    output = asyncio.run(EditorAgent(llm=llm).run(EditorInput(
        task_id="B_SOURCE_GAP", draft=draft, sources=sources, current_version=4,
    )))
    assert output.status == AgentStatus.COMPLETED
    assert output.error is None
    assert output.version == 5
    assert output.edited_article == draft
    assert output.edited_article is not draft
    assert expected in "；".join(output.source_issues)
    assert "资料不足" in output.editing_report.content_changes
    assert not llm.calls


def test_editor_reports_model_detected_gaps_without_saving_its_rewritten_facts():
    draft = make_article(content="原稿仍需补充具体统计口径。  \n")
    llm = FakeLLM([{
        **EDITOR_RESPONSE, "content": "模型擅自增加的统计数字：99%",
        "source_issues": ["  补充统计口径的官方出处  ", "补充统计口径的官方出处", " "],
    }])
    output = asyncio.run(EditorAgent(llm=llm).run(EditorInput(
        task_id="B_MODEL_GAP", draft=draft, sources=[make_source()],
    )))
    assert output.edited_article == draft
    assert output.source_issues == ["补充统计口径的官方出处"]
    assert "99%" not in output.edited_article.content
    assert "来源摘要" in llm.calls[0]["user"]
    assert "source_issues" in llm.calls[0]["system"]


def test_editor_does_not_accept_a_new_unknown_source_reference():
    draft = make_article(content="保留真实来源 [SRC_0001]")
    llm = FakeLLM([{**EDITOR_RESPONSE, "content": "改稿引入未知引用 [SRC_9999]"}])
    output = asyncio.run(EditorAgent(llm=llm).run(EditorInput(
        task_id="B_BAD_CITATION", draft=draft, sources=[make_source()],
    )))
    assert output.edited_article == draft
    assert "SRC_9999" in output.source_issues[0]


def test_editor_passes_sources_requirements_and_all_existing_review_context():
    llm = FakeLLM([{**EDITOR_RESPONSE, "content": "精简后的事实 [SRC_0001]"}])
    output = asyncio.run(EditorAgent(llm=llm).run(EditorInput(
        task_id="B_EDIT_OK", draft=make_article(content="原稿事实 [SRC_0001]"),
        sources=[make_source()], requirements=make_requirements(),
        current_version=7, review_comments="精简导语并保留引用",
        revision_request=RevisionRequest(
            target=RevisionTarget.EDITOR, reason="导语过长", requirements=["合并重复段落"],
        ),
    )))
    assert output.status == AgentStatus.COMPLETED
    assert output.version == 8 and not output.source_issues
    assert output.edited_article.content == "精简后的事实 [SRC_0001]"
    prompt = llm.calls[0]["user"]
    for text in ("SRC_0001", "https://example.com/article", "来源摘要", "精简导语", "合并重复段落", "客观新闻报道"):
        assert text in prompt


def test_editor_retries_invalid_source_issues_schema():
    llm = FakeLLM([{**EDITOR_RESPONSE, "source_issues": "不是列表"}, EDITOR_RESPONSE])
    output = asyncio.run(EditorAgent(llm=llm).run(EditorInput(
        task_id="B_SCHEMA", draft=make_article(), sources=[make_source()],
    )))
    assert output.status == AgentStatus.COMPLETED
    assert not output.source_issues
    assert len(llm.calls) == 2


@pytest.mark.parametrize("model_decision", [CHIEF_APPROVE, CHIEF_EDIT, CHIEF_RESEARCH])
def test_chief_routes_editor_source_issues_to_existing_reporter_revision(model_decision):
    payload = chief_input()
    payload.editor_source_issues = ["补充官方统计口径"]
    llm = FakeLLM([model_decision])
    output = asyncio.run(ChiefReviewAgent(llm=llm).run(payload))
    assert output.chief_decision == ChiefDecision.REQUEST_RESEARCH
    assert output.revision_request.target == RevisionTarget.REPORTER
    assert "补充官方统计口径" in output.revision_request.requirements
    assert "补充官方统计口径" in llm.calls[0]["user"]


@pytest.mark.parametrize("human_model, exhausted", [(True, False), (False, True)])
def test_editor_source_feedback_respects_human_decision_and_revision_cap(human_model, exhausted):
    payload = chief_input(revision_round=2 if exhausted else 0)
    payload.editor_source_issues = ["补充原始出处"]
    output = asyncio.run(ChiefReviewAgent(
        llm=FakeLLM([CHIEF_HUMAN if human_model else CHIEF_APPROVE]),
    ).run(payload))
    assert output.chief_decision == ChiefDecision.HUMAN_REVIEW
    assert output.revision_request is None
    assert "补充原始出处" in output.review_comments
    if exhausted:
        assert "修改轮次已达上限" in output.review_comments


GAP_EDIT = {**EDIT, "source_issues": ["补充另一所高校的官方案例"]}


@pytest.mark.parametrize("use_sql", [False, True])
def test_source_gap_research_versions_manual_recheck_and_export_end_to_end(use_sql, db_settings):
    new_queries = {"queries": ["另一所高校官方案例"]}
    rewritten = {**DRAFT, "title": "补采后标题", "content": "补采后正文引用 [SRC_0002]"}
    edited = {**EDIT, "title": "补采后标题", "content": "编辑稿引用 [SRC_0002]"}
    search = FakeSearch({
        QUERIES["queries"][0]: [make_hit()],
        "另一所高校官方案例": [make_hit("补采官方案例", url="https://official.example.com/new")],
    })
    llm = FakeLLM([
        PLAN, QUERIES, DRAFT, GAP_EDIT, EXTRACT, VERIFY, APPROVE,
        new_queries, rewritten, edited, EXTRACT, VERIFY, APPROVE,
        EXTRACT, VERIFY, APPROVE,
    ])
    workflow = NewsroomWorkflow(agents=create_default_agents(llm=llm, search=search))
    app = create_app(settings=db_settings, workflow=workflow) if use_sql else create_app(
        task_store=InMemoryTaskStore(), workflow=workflow,
    )
    with TestClient(app) as client:
        task_id = ready_task(client)
        prefix = f"{API}/{task_id}/article"
        final = client.get(f"{API}/{task_id}").json()["data"]
        assert final["article_version"] == 4 and final["revision_round"] == 1
        assert final["editor_source_issues"] == []
        history = client.get(f"{prefix}/versions").json()["data"]["items"]
        assert [v["editor_name"] for v in history] == ["reporter", "editor", "reporter", "editor"]
        old = client.get(f"{prefix}/versions/2").json()["data"]
        assert old["content"] == DRAFT["content"]
        assert "资料不足" in old["change_summary"]
        assert "补充另一所高校的官方案例" in llm.calls[7]["user"]
        # FactChecker also uses D's search adapter in the existing workflow.
        assert search.queries == [
            QUERIES["queries"][0], EXTRACT["claims"][0],
            "另一所高校官方案例", EXTRACT["claims"][0],
        ]
        response = client.put(prefix, json={**EDIT_REQUEST, "base_version": 4})
        assert response.status_code == 202, response.text
        wait_for_status(client, task_id, "PENDING_REVIEW")
        wait_idle(client, task_id)
        assert client.get(f"{prefix}/versions/2").json()["data"] == old
        exported = client.get(f"{prefix}/export", params={"format": "md"})
        assert exported.status_code == 200
        assert exported.headers["x-article-version"] == "5"
        assert EDIT_REQUEST["content"] in exported.text
        assert "[SRC_0002] 补采官方案例" in exported.text
        assert "https://official.example.com/new" in exported.text
        assert len(llm.calls) == 16


def test_source_issues_visible_to_api_and_persisted_then_cleared_by_manual_edit(db_settings):
    workflow = NewsroomWorkflow(agents=create_default_agents(
        llm=FakeLLM([PLAN, QUERIES, DRAFT, GAP_EDIT, EXTRACT, VERIFY, HUMAN_REVIEW]),
        search=FakeSearch(default=[make_hit()]),
    ))
    with TestClient(create_app(settings=db_settings, workflow=workflow)) as client:
        task_id = ready_task(client, status="HUMAN_REVIEW")
        detail = client.get(f"{API}/{task_id}").json()["data"]
        assert detail["editor_source_issues"] == GAP_EDIT["source_issues"]
        result = client.portal.call(workflow.get_state, task_id)
        assert result.interrupt["editor_source_issues"] == GAP_EDIT["source_issues"]
    recheck = NewsroomWorkflow(agents=create_default_agents(
        llm=FakeLLM([EXTRACT, VERIFY, APPROVE]), search=FakeSearch(default=[make_hit()]),
    ))
    with TestClient(create_app(settings=db_settings, workflow=recheck)) as client:
        assert client.get(f"{API}/{task_id}").json()["data"]["editor_source_issues"] == GAP_EDIT["source_issues"]
        response = client.put(f"{API}/{task_id}/article", json=EDIT_REQUEST)
        assert response.status_code == 202, response.text
        assert response.json()["data"]["editor_source_issues"] == []
        wait_for_status(client, task_id, "PENDING_REVIEW")
        wait_idle(client, task_id)
        assert client.get(f"{API}/{task_id}/article/export").status_code == 200


@pytest.mark.parametrize("format", ["txt", "md"])
def test_export_includes_only_package_references_in_order_with_available_metadata(format):
    with make_client() as client:
        task_id = ready_task(client)
        tasks = client.app.state.task_service
        state = client.portal.call(tasks.get_task, task_id)
        first = state.research_sources[0]
        first.publisher = "原始发布机构"
        first.published_at = datetime(2026, 12, 18, 9, tzinfo=timezone.utc)
        state.research_sources.extend([
            make_source("SRC_0002", title="第二来源", url="https://official.example.com/b"),
            make_source("SRC_0003", title="未纳入交付的来源", url="https://extra.example.com/c"),
        ])
        state.delivery_package.source_ids = ["SRC_0002", "SRC_0001"]
        client.portal.call(tasks.save_state, state)
        response = client.get(f"{API}/{task_id}/article/export", params={"format": format})
        assert response.status_code == 200, response.text
        text = response.text
        assert text.index("[SRC_0002]") < text.index("[SRC_0001]")
        for expected in ("https://official.example.com/b", "原始发布机构", first.published_at.isoformat(), "https://search.example.com/a"):
            assert expected in text
        assert "SRC_0003" not in text and "extra.example.com" not in text


@pytest.mark.parametrize("corruption", ["empty_ids", "missing_id", "duplicate_ids", "ambiguous_id"])
def test_export_rejects_missing_or_ambiguous_package_sources_and_releases_lock(corruption):
    with make_client() as client:
        task_id = ready_task(client)
        tasks = client.app.state.task_service
        state = client.portal.call(tasks.get_task, task_id)
        if corruption == "empty_ids":
            state.delivery_package.source_ids = []
        elif corruption == "missing_id":
            state.delivery_package.source_ids.append("SRC_9999")
        elif corruption == "duplicate_ids":
            state.delivery_package.source_ids *= 2
        else:
            state.research_sources.append(state.research_sources[0].model_copy(deep=True))
        client.portal.call(tasks.save_state, state)
        response = client.get(f"{API}/{task_id}/article/export")
        assert response.status_code == 409, response.text
        assert response.json()["code"] == 2002
        assert "content-disposition" not in response.headers
        assert client.portal.call(tasks.try_acquire_lock, task_id, "check-release")
        client.portal.call(tasks.release_lock, task_id, "check-release")
