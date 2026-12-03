"""The merged installed choices URL applies the original permissions before a lookup."""
import sqlite3
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api import database_tools
from backend.services.auth import get_current_user


@pytest.fixture
def tools():
    app = FastAPI()
    app.include_router(database_tools.router)
    service = Mock()
    service.choices.return_value = {"options": [], "has_more": False}
    app.dependency_overrides[database_tools.get_database_tools] = lambda: service
    return app, service


@pytest.mark.parametrize("kind", ["reports", "operations", "preparations"])
def test_installed_choices_permissions_and_empty_options(tools, kind):
    app, service = tools
    path = f"/api/database/tools/{kind}/tool/choices/field"
    body = dict(inputs={"source": 1}, search="lab", page=2)
    with TestClient(app, client=("127.0.0.1", 5000)) as client:
        assert client.post(path, json=body).status_code == 401
        for role, remote in (("viewer", False), ("user", True), ("admin", True), ("admin", False)):
            app.dependency_overrides[get_current_user] = lambda: {"role": role}
            headers = {"cf-ray": "tunnel"} if remote else {}
            service.reset_mock()
            response = client.post(path, json=body, headers=headers)
            if kind == "reports" or (role == "admin" and not remote):
                assert response.status_code == 200
                assert response.json() == {"options": [], "has_more": False}
                service.choices.assert_called_once_with("tool", "field", {"source": 1}, "lab", 2, kind=kind[:-1])
            else:
                assert response.status_code == 403
                service.choices.assert_not_called()
        service.choices.side_effect = sqlite3.OperationalError("Could not open database")
        assert client.post(path, json=body).status_code == 503


def test_draft_choices_keep_their_own_handler(tools):
    app, service = tools
    app.dependency_overrides[get_current_user] = lambda: {"role": "admin", "user_id": "u-1"}
    service.draft_choices.return_value = {"options": []}
    with TestClient(app, client=("127.0.0.1", 5000)) as client:
        path = "/api/database/tools/drafts/draft-key/choices/field"
        assert client.post(path, json={}, headers={"cf-ray": "tunnel"}).status_code == 403
        assert client.post(path, json={}).json() == {"options": []}
        assert client.post("/api/database/tools/unknown/tool/choices/field", json={}).status_code == 422
    service.draft_choices.assert_called_once_with("draft-key", "u-1", "field", {}, "", 1)
    service.choices.assert_not_called()
