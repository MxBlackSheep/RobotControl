"""Check the built-in target through the monitoring route without opening SQL Server.

Failure cases: missing config loses the install default, a configured target is ignored,
or unreadable or malformed config opens SQL or fails without giving the operator a reason.
Run: .venv/Scripts/python.exe -m backend.e2e.built_in_connection_check
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

import pyodbc
from fastapi import FastAPI
from fastapi.testclient import TestClient


def check(case):
    default = {"server": r"LOCALHOST\HAMILTON", "database": "EvoYeast"}
    configured = {"server": "127.0.0.1,32123", "database": "check_configured"}
    with tempfile.TemporaryDirectory() as install:
        root = Path(install)
        folder = root / "data/config"
        folder.mkdir(parents=True)
        path = folder / "built-in-connection.json"
        if case == "configured":
            path.write_text(json.dumps(configured), encoding="utf-8")
        elif case == "unreadable":
            path.mkdir()
        elif case == "malformed":
            path.write_text("{", encoding="utf-8")
        elif case == "incomplete":
            path.write_text('{"server":"example"}', encoding="utf-8")

        with patch("backend.utils.data_paths.__file__", str(root / "backend/utils/data_paths.py")):
            from backend.api import monitoring

        app = FastAPI()
        app.include_router(monitoring.router, prefix="/api/monitoring")
        app.dependency_overrides[monitoring.get_current_user] = lambda: {}
        with patch("pyodbc.connect", side_effect=pyodbc.Error("offline check")) as connect, \
             patch("backend.services.database_tools.get_database_tools") as tools:
            tools.return_value.connection_health.return_value = {"connections": [], "checked_at": None}
            response = TestClient(app).get("/api/monitoring/databases")
        response.raise_for_status()
        entry = response.json()["data"]["built_in"]
        assert entry["id"] == "built-in" and entry["state"] == "failed", entry
        if case in {"unreadable", "malformed", "incomplete"}:
            connect.assert_not_called()
            assert path.name in entry["message"], entry
        else:
            target = configured if case == "configured" else default
            assert all(entry[key] == value for key, value in target.items()), entry
            connect.assert_called_once()
            conn_str = connect.call_args.args[0].split(";")
            assert "SERVER=" + target["server"] in conn_str and "DATABASE=" + target["database"] in conn_str
        print(case, "passed")


if __name__ == "__main__":
    if len(sys.argv) == 2:
        check(sys.argv[1])
    else:
        for case in ("missing", "configured", "unreadable", "malformed", "incomplete"):
            subprocess.run([sys.executable, "-m", "backend.e2e.built_in_connection_check", case], check=True)
