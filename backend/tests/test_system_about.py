"""About reads installed versions with the same catalogue and restricts machine paths."""
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import version
from backend.api import system
from backend.services.auth import get_current_user
from backend.services.database_packages import PackageCatalogue, PackageError


def test_about_versions_are_signed_in_and_paths_are_admin_only(tmp_path, monkeypatch):
    app = FastAPI()
    app.include_router(system.router)
    install = tmp_path / "selected"
    install.mkdir()
    manifest = install / "current.json"
    defaults = tmp_path / "defaults"
    defaults.mkdir()
    catalogue = PackageCatalogue(tmp_path / "empty", defaults)
    monkeypatch.setattr(system, "get_database_tools", lambda: SimpleNamespace(catalogue=catalogue))
    monkeypatch.setattr(system, "pyhsl_install_folder", lambda: install)
    monkeypatch.setattr(system, "get_data_path", lambda: tmp_path / "data")
    path = "/api/system/about"
    with TestClient(app, client=("192.0.2.1", 5000)) as client:
        assert client.get(path).status_code == 401
        app.dependency_overrides[get_current_user] = lambda: {"role": "viewer"}
        empty = client.get(path)
        assert empty.json() == {
            "robotcontrol_version": version.__version__, "robotcontrol_build": "development",
            "pyhsl_release": "Not found", "packages": [],
        }
        manifest.write_text("[]", encoding="utf-8")
        assert client.get(path).json()["pyhsl_release"] == "Not found"
        manifest.write_text(json.dumps({"release": "1.2.3", "data": str(tmp_path / "private")}), encoding="utf-8")
        catalogue = PackageCatalogue(tmp_path / "seeded", Path(__file__).resolve().parents[2] / "database_packages")
        read = client.get(path).json()
        assert read["pyhsl_release"] == "1.2.3"
        assert read["packages"] == [
            {key: package[key] for key in ("id", "name", "version")} for package in catalogue.packages()
        ]
        assert read["packages"]
        assert str(tmp_path) not in str(read)
        app.dependency_overrides[get_current_user] = lambda: {"role": "admin"}
        assert client.get(path).json() == {**read, "data_folder": str(tmp_path / "data")}


def test_about_package_storage_failure_is_visible(monkeypatch):
    app = FastAPI()
    app.include_router(system.router)
    app.dependency_overrides[get_current_user] = lambda: {"role": "user"}

    def unavailable():
        raise PackageError("Catalogue unavailable", 409)

    monkeypatch.setattr(system, "get_database_tools", unavailable)
    with TestClient(app) as client:
        assert client.get("/api/system/about").status_code == 503
