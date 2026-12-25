"""Authenticated client for existing business API tests."""
from fastapi.testclient import TestClient as FastAPIClient


class TestClient(FastAPIClient):
    __test__ = False

    def __enter__(self):
        super().__enter__()
        credentials = {"username": "editor01", "password": "test-only-account"}
        created = self.post("/api/news/auth/register", json={**credentials, "display_name": "编辑"})
        assert created.status_code in (201, 409)
        result = self.post("/api/news/auth/login", json=credentials)
        assert result.status_code == 200, result.text
        self.headers["Authorization"] = "Bearer " + result.json()["data"]["access_token"]
        return self
