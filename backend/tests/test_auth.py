import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

AUTH = "/api/news/auth"
TASKS = "/api/news/tasks"
RESTORE = {"X-Newsroom-Request": "restore"}
PASSWORD = "sample-pass-01"


@pytest.fixture()
def browser(db_settings):
    with TestClient(create_app(settings=db_settings)) as client:
        yield client


def register(client, name):
    response = client.post(AUTH + "/register", json={
        "username": name, "display_name": "张编辑", "password": PASSWORD,
    })
    assert response.status_code == 201, response.text
    assert response.json()["data"]["role"] == "user"
    assert "password" not in response.text


def login(client, name, password=PASSWORD):
    response = client.post(AUTH + "/login", json={"username": name, "password": password})
    assert response.status_code == 200, response.text
    assert "httponly" in response.headers["set-cookie"].lower()
    data = response.json()["data"]
    assert 28790 <= data["expires_in"] <= 28800
    return {"Authorization": "Bearer " + data["access_token"]}


def test_registration_validation(browser):
    payload = {"username": "Writer", "display_name": "编辑", "password": PASSWORD}
    for changes in [{"role": "admin"}, {"display_name": " "}, {"password": "123"}, {"password": " " * 10}]:
        response = browser.post(AUTH + "/register", json={**payload, **changes})
        assert response.status_code == 400
        assert PASSWORD not in response.text
    register(browser, "writer")
    assert browser.post(AUTH + "/register", json=payload).status_code == 409
    for name in ("writer", "missing"):
        response = browser.post(AUTH + "/login", json={"username": name, "password": "wrong"})
        assert response.status_code == 401
        assert response.json()["code"] == 1002


def test_session_restore_logout(browser):
    register(browser, "writer")
    headers = login(browser, "Writer")
    cookie = browser.cookies.get("newsroom_restore")
    assert browser.get(AUTH + "/me", headers=headers).json()["data"]["username"] == "writer"
    assert browser.get(TASKS).status_code == 401
    assert browser.post(AUTH + "/restore").status_code == 403
    assert browser.post(AUTH + "/restore", headers={**RESTORE, "Origin": "https://other.test"}).status_code == 403
    restored = browser.post(AUTH + "/restore", headers=RESTORE)
    assert restored.json()["data"]["user"]["username"] == "writer"
    assert browser.post(AUTH + "/logout", headers=headers).status_code == 200
    assert browser.get(AUTH + "/me", headers=headers).status_code == 401
    browser.cookies.set("newsroom_restore", cookie)
    assert browser.post(AUTH + "/restore", headers=RESTORE).status_code == 401


def test_change_password_invalidates_all_sessions(browser):
    register(browser, "writer")
    first = login(browser, "writer")
    second = login(browser, "writer")
    new = "different-password"
    for old, password, status in [("bad", new, 400), (PASSWORD, PASSWORD, 400), (PASSWORD, new, 200)]:
        response = browser.post(AUTH + "/change-password", headers=second, json={
            "old_password": old, "new_password": password,
        })
        assert response.status_code == status
    for headers in (first, second):
        assert browser.get(TASKS, headers=headers).status_code == 401
    assert browser.post(AUTH + "/login", json={"username": "writer", "password": PASSWORD}).status_code == 401
    login(browser, "writer", new)


def test_task_isolation_and_admin(browser, tmp_path):
    register(browser, "alice")
    owner = login(browser, "alice")
    task = browser.post(TASKS, json={"topic": "测试新闻"}, headers=owner).json()["data"]["task_id"]
    url = TASKS + "/" + task
    register(browser, "bob")
    other = login(browser, "bob")
    assert browser.get(TASKS, headers=other).json()["data"]["total"] == 0
    assert browser.get(TASKS, headers=owner).json()["data"]["total"] == 1
    for suffix in ("", "/events", "/article", "/article/versions", "/article/versions/1",
                   "/article/export", "/delivery/export", "/reports/fact-check", "/reports/special-check"):
        assert browser.get(url + suffix, headers=other).status_code == 404
    for suffix in ("/execute", "/cancel", "/pause", "/resume", "/human-review", "/delivery/confirm"):
        assert browser.post(url + suffix, headers=other, json={}).status_code == 404
    assert browser.put(url + "/article", headers=other, json={}).status_code == 404
    with sqlite3.connect(tmp_path / "newsroom-test.db") as db:
        db.execute("UPDATE users SET role='admin' WHERE username='bob'")
    assert browser.get(url, headers=other).status_code == 200
    assert browser.post(url + "/cancel", headers=other).status_code == 403
    assert browser.post(url + "/cancel", headers=owner).status_code == 200


def test_disable_and_expire(browser, tmp_path):
    register(browser, "alice")
    headers = login(browser, "alice")
    with sqlite3.connect(tmp_path / "newsroom-test.db") as db:
        assert db.execute("SELECT password_hash FROM users").fetchone()[0].startswith("$argon2id$")
        db.execute("UPDATE auth_sessions SET expires_at=0")
    assert browser.get(TASKS, headers=headers).status_code == 401
    assert browser.post(AUTH + "/restore", headers=RESTORE).status_code == 401
    headers = login(browser, "alice")
    with sqlite3.connect(tmp_path / "newsroom-test.db") as db:
        db.execute("UPDATE users SET is_active=0")
    assert browser.get(TASKS, headers=headers).status_code == 401


def test_anonymous_and_rate_limit(browser):
    for path in (TASKS, "/api/news/knowledge/documents", "/api/news/demo/meta"):
        assert browser.get(path).status_code == 401
    for _ in range(21):
        response = browser.post(AUTH + "/login", json={"username": "ghost", "password": "wrong"})
    assert response.status_code == 429


def test_upgrade_preserves_legacy_tasks_and_versions(db_settings, tmp_path):
    path = tmp_path / "newsroom-test.db"
    with TestClient(create_app(settings=db_settings)) as client:
        register(client, "alice")
        owner = login(client, "alice")
        task = client.post(TASKS, json={"topic": "历史任务"}, headers=owner).json()["data"]["task_id"]
    with sqlite3.connect(path) as db:
        # Recreate the pre-auth table in this test database, without the new FK.
        columns = [row for row in db.execute("PRAGMA table_info(tasks)") if row[1] != "user_id"]
        names = ", ".join(row[1] for row in columns)
        definitions = ", ".join(
            f"{row[1]} {row[2]}" + (" PRIMARY KEY" if row[5] else "") for row in columns
        )
        db.execute(f"CREATE TABLE legacy_tasks ({definitions})")
        db.execute(f"INSERT INTO legacy_tasks SELECT {names} FROM tasks")
        db.execute("DROP TABLE tasks")
        db.execute("ALTER TABLE legacy_tasks RENAME TO tasks")
        db.execute("""INSERT INTO article_versions
            (task_id,article_id,version_number,title,content,editor_name,change_summary,created_at)
            VALUES (?, 'ART_OLD', 1, '旧标题', '旧正文', 'reporter', '初稿', CURRENT_TIMESTAMP)""", (task,))
        previous = db.execute("SELECT state_json FROM tasks").fetchone()
    for _ in range(2):
        with TestClient(create_app(settings=db_settings)) as client:
            assert client.get(TASKS, headers=login(client, "alice")).json()["data"]["total"] == 0
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT state_json FROM tasks WHERE user_id IS NULL").fetchall() == [previous]
        assert db.execute("SELECT content FROM article_versions").fetchall() == [("旧正文",)]
        db.execute("UPDATE users SET role='admin'")
    with TestClient(create_app(settings=db_settings)) as client:
        admin = login(client, "alice")
        assert client.get(TASKS, headers=admin).json()["data"]["total"] == 1
        assert client.get(f"{TASKS}/{task}/article/versions/1", headers=admin).json()["data"]["content"] == "旧正文"
