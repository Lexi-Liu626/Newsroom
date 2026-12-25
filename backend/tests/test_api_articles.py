import time

import pytest
from fastapi.testclient import TestClient

from app.graph.nodes import create_default_agents
from app.graph.workflow import NewsroomWorkflow
from app.main import create_app
from app.schemas.enums import ChiefDecision, FactCheckOverallResult, SpecialCheckResult
from tests.fakes import FakeLLM, FakeSearch, make_hit
from tests.test_api_execution import API, create_task, make_client, wait_for_status
from tests.test_execution_service import (
    APPROVE, EXTRACT, HAPPY_RESPONSES, HUMAN_RESPONSES, VERIFY,
)

EDIT_REQUEST = {
    "base_version": 2,
    "title": "人工修订的标题",
    "content": "第一段含中文与标点。\n\n第二段保留空格。  ",
    "change_summary": "修正措辞并保留段落",
}


def wait_idle(client, task_id):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if not client.app.state.execution_service.is_running(task_id):
            return
        time.sleep(0.01)
    raise AssertionError("background job did not finish")


def ready_task(client, status="PENDING_REVIEW"):
    task_id = create_task(client)
    assert client.post(f"{API}/{task_id}/execute").status_code == 202
    wait_for_status(client, task_id, status)
    wait_idle(client, task_id)
    return task_id


def test_article_queries_and_manual_edit_recheck_flow():
    with make_client([*HAPPY_RESPONSES, EXTRACT, VERIFY, APPROVE], slow=True) as client:
        task_id = ready_task(client)
        prefix = f"{API}/{task_id}/article"
        current = client.get(prefix).json()["data"]
        assert current["version_number"] == 2
        versions = client.get(f"{prefix}/versions").json()["data"]["items"]
        assert [v["version_number"] for v in versions] == [1, 2]
        assert all("content" not in v for v in versions)
        old = client.get(f"{prefix}/versions/2").json()["data"]
        assert old == current

        response = client.put(prefix, json=EDIT_REQUEST)
        assert response.status_code == 202, response.text
        started = response.json()["data"]
        assert started["article_version"] == 3
        assert started["latest_fact_check"] is None
        assert started["latest_special_check"] is None
        assert started["delivery"] is None
        blocked = client.get(f"{prefix}/export")
        assert blocked.status_code == 409
        final = wait_for_status(client, task_id, "PENDING_REVIEW")
        wait_idle(client, task_id)
        assert final["latest_fact_check"]["article_version"] == 3
        assert final["latest_special_check"]["article_version"] == 3
        assert final["delivery"]["article_version"] == 3
        assert client.get(f"{prefix}/versions/2").json()["data"] == old
        new = client.get(prefix).json()["data"]
        assert new["editor_name"] == "human"
        assert new["content"] == EDIT_REQUEST["content"]
        assert new["change_summary"] == EDIT_REQUEST["change_summary"]

        stale = client.put(prefix, json=EDIT_REQUEST)
        assert stale.status_code == 409
        assert stale.json()["code"] == 2002
        assert len(client.get(f"{prefix}/versions").json()["data"]["items"]) == 3
        # The rejected request must release its lock so the approved v3 exports.
        assert client.get(f"{prefix}/export").status_code == 200


def test_edit_from_human_review_reuses_existing_recheck_entry():
    with make_client([*HUMAN_RESPONSES, EXTRACT, VERIFY, APPROVE]) as client:
        task_id = ready_task(client, status="HUMAN_REVIEW")
        response = client.put(f"{API}/{task_id}/article", json=EDIT_REQUEST)
        assert response.status_code == 202
        final = wait_for_status(client, task_id, "PENDING_REVIEW")
        assert final["article_version"] == 3
        wait_idle(client, task_id)


@pytest.mark.parametrize("updates", [
    {"base_version": 0}, {"base_version": True}, {"base_version": 2.0},
    {"title": "  "}, {"content": "\n\t"}, {"change_summary": ""},
    {"version": 99}, {"title": "长" * 501},
])
def test_manual_edit_rejects_invalid_or_extra_fields(updates):
    with make_client() as client:
        task_id = create_task(client)
        response = client.put(f"{API}/{task_id}/article", json={**EDIT_REQUEST, **updates})
        assert response.status_code == 400, response.text
        assert response.json()["code"] == 1001


def test_article_errors_are_explicit_and_history_is_scoped_to_task():
    with make_client() as client:
        empty = create_task(client)
        assert client.get(f"{API}/{empty}/article").status_code == 404
        assert client.get(f"{API}/{empty}/article/versions").json()["data"] == {"items": []}
        assert client.put(f"{API}/{empty}/article", json=EDIT_REQUEST).status_code == 409
        populated = ready_task(client)
        assert client.get(f"{API}/{populated}/article/versions/99").status_code == 404
        assert client.get(f"{API}/{populated}/article/versions/0").status_code == 400
        assert client.get(f"{API}/{empty}/article/versions/2").status_code == 404
        for suffix in ["article", "article/versions", "article/versions/1", "article/export"]:
            missing = client.get(f"{API}/MISSING/{suffix}")
            assert missing.status_code == 404
            assert missing.json()["code"] == 2001
        assert client.put(f"{API}/MISSING/article", json=EDIT_REQUEST).status_code == 404


@pytest.mark.parametrize("format", ["txt", "md"])
def test_export_preserves_exact_saved_text_without_changing_delivery(format):
    with make_client([*HAPPY_RESPONSES, EXTRACT, VERIFY, APPROVE]) as client:
        task_id = ready_task(client)
        prefix = f"{API}/{task_id}/article"
        assert client.put(prefix, json=EDIT_REQUEST).status_code == 202
        wait_for_status(client, task_id, "PENDING_REVIEW")
        wait_idle(client, task_id)
        saved = client.get(f"{prefix}/versions/3").json()["data"]
        before = client.get(f"{API}/{task_id}").json()["data"]
        response = client.get(f"{prefix}/export", params={"format": format}, headers={
            "Origin": "http://localhost:5173"
        })
        assert response.status_code == 200, response.text
        title = f'# {saved["title"]}' if format == "md" else saved["title"]
        heading = "## 参考来源" if format == "md" else "参考来源"
        references = "1. [SRC_0001] 检索到的资料\n   URL: https://search.example.com/a"
        assert response.content == (
            f'{title}\n\n{saved["content"]}\n\n{heading}\n\n{references}'
        ).encode("utf-8")
        assert response.headers["x-article-version"] == "3"
        assert response.headers["content-disposition"].endswith(f'_v3.{format}"')
        assert "charset=utf-8" in response.headers["content-type"]
        assert "Content-Disposition" in response.headers["access-control-expose-headers"]
        assert client.get(f"{API}/{task_id}").json()["data"] == before
        assert client.post(f"{API}/{task_id}/delivery/confirm", json={"confirmed": True}).status_code == 200
        assert client.get(f"{prefix}/export", params={"format": format}).content == response.content
        assert client.put(prefix, json={**EDIT_REQUEST, "base_version": 3}).status_code == 409


def test_export_rejects_unreviewed_format_and_running_lock():
    with make_client() as client:
        empty = create_task(client)
        assert client.get(f"{API}/{empty}/article/export").status_code == 409
        task_id = ready_task(client)
        prefix = f"{API}/{task_id}/article/export"
        invalid = client.get(prefix, params={"format": "pdf"})
        assert invalid.status_code == 400
        tasks = client.app.state.task_service
        assert client.portal.call(tasks.try_acquire_lock, task_id, "held-for-test")
        busy = client.get(prefix)
        assert busy.status_code == 409
        assert busy.json()["code"] == 2003
        client.portal.call(tasks.release_lock, task_id, "held-for-test")
        assert client.get(prefix).status_code == 200


def test_edit_confirm_and_cancel_respect_same_task_lock():
    with make_client() as client:
        task_id = ready_task(client)
        tasks = client.app.state.task_service
        assert client.portal.call(tasks.try_acquire_lock, task_id, "another-operation")
        for suffix, payload in [
            ("article", EDIT_REQUEST),
            ("delivery/confirm", {"confirmed": True}),
            ("cancel", None),
        ]:
            if suffix == "article":
                response = client.put(f"{API}/{task_id}/{suffix}", json=payload)
            else:
                response = client.post(f"{API}/{task_id}/{suffix}", json=payload)
            assert response.status_code == 409
            assert response.json()["code"] == 2003
        client.portal.call(tasks.release_lock, task_id, "another-operation")
        assert client.post(f"{API}/{task_id}/cancel").status_code == 200
        assert client.get(f"{API}/{task_id}/article/export").status_code == 409


@pytest.mark.parametrize("corruption", [
    "package_version", "report_id", "article_id", "approval", "failed_fact",
    "blocked_special", "body", "missing_history",
])
def test_export_rejects_inconsistent_delivery(corruption, monkeypatch):
    with make_client() as client:
        task_id = ready_task(client)
        tasks = client.app.state.task_service
        state = client.portal.call(tasks.get_task, task_id)
        if corruption == "package_version":
            state.delivery_package.article_version += 1
        elif corruption == "report_id":
            state.delivery_package.fact_check_report_id = "OTHER_REPORT"
        elif corruption == "article_id":
            state.delivery_package.article_id = "OTHER_ARTICLE"
        elif corruption == "approval":
            state.chief_decision = ChiefDecision.HUMAN_REVIEW
        elif corruption == "failed_fact":
            state.fact_check_report.overall_result = FactCheckOverallResult.FAILED
        elif corruption == "blocked_special":
            state.special_check_report.result = SpecialCheckResult.BLOCKED
        elif corruption == "body":
            state.edited_article.content = "绕过版本保存篡改的正文"
        elif corruption == "missing_history":
            client.app.state.task_service._store._versions.clear()

        async def corrupted_get(task):
            return state
        # Simulate inconsistent upstream data without weakening production validators.
        monkeypatch.setattr(tasks, "get_task", corrupted_get)
        response = client.get(f"{API}/{task_id}/article/export")
        assert response.status_code == 409, response.text
        assert "content-disposition" not in response.headers
        assert client.portal.call(tasks.try_acquire_lock, task_id, "released")
        client.portal.call(tasks.release_lock, task_id, "released")


def test_sql_article_api_survives_restart_and_exports_same_file(db_settings):
    workflow = NewsroomWorkflow(agents=create_default_agents(
        llm=FakeLLM([*HAPPY_RESPONSES, EXTRACT, VERIFY, APPROVE]),
        search=FakeSearch(default=[make_hit()]),
    ))
    with TestClient(create_app(settings=db_settings, workflow=workflow)) as client:
        task_id = ready_task(client)
        prefix = f"{API}/{task_id}/article"
        assert client.put(prefix, json=EDIT_REQUEST).status_code == 202
        wait_for_status(client, task_id, "PENDING_REVIEW")
        wait_idle(client, task_id)
        history = client.get(f"{prefix}/versions").json()["data"]
        exported = client.get(f"{prefix}/export").content
        assert len(history["items"]) == 3

    with TestClient(create_app(settings=db_settings)) as client:
        assert client.get(f"{prefix}/versions").json()["data"] == history
        assert client.get(prefix).json()["data"]["editor_name"] == "human"
        response = client.get(f"{prefix}/export")
        assert response.status_code == 200, response.text
        assert response.content == exported
