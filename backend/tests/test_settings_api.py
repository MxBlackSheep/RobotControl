"""Settings writes must validate and persist without permitting remote or non-admin changes."""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import lab_settings
from backend.api import settings
from backend.services.auth import get_current_user
from backend.utils.data_paths import get_path_manager


@pytest.fixture
def settings_api(tmp_path, monkeypatch):
    monkeypatch.setattr(get_path_manager(), "config_path", tmp_path / "config")
    monkeypatch.setattr(get_path_manager(), "backups_path", tmp_path / "backups")
    monkeypatch.setattr(lab_settings, "LEGACY_ENV_FILE", tmp_path / ".env")
    app = FastAPI()
    app.include_router(settings.router)
    app.dependency_overrides[get_current_user] = lambda: {"role": "admin"}
    return app, tmp_path


@pytest.mark.parametrize("endpoint,body", [
    ("/pyhsl", {"install_folder": None}),
    ("/lab/automatic_recording", {"value": "Off"}),
])
def test_settings_require_admin_reads_and_local_admin_writes(settings_api, endpoint, body):
    app, root = settings_api
    if endpoint == "/pyhsl":
        body = {"install_folder": str(root / "PyHSL-alt")}
    with TestClient(app, client=("127.0.0.1", 5000)) as client:
        get_path = "/api/settings" + ("/pyhsl" if endpoint == "/pyhsl" else "/lab")
        put_path = "/api/settings" + endpoint
        del app.dependency_overrides[get_current_user]
        assert client.get(get_path).status_code == 401
        assert client.put(put_path, json=body).status_code == 401
        app.dependency_overrides[get_current_user] = lambda: {"role": "user"}
        assert client.get(get_path).status_code == 403
        assert client.put(put_path, json=body).status_code == 403
        app.dependency_overrides[get_current_user] = lambda: {"role": "admin"}
        assert client.put(put_path, json=body, headers={"cf-ray": "tunnel"}).status_code == 403
        assert not (root / "config/lab-settings.json").exists()
        assert client.get(get_path, headers={"cf-ray": "tunnel"}).status_code == 200
        assert client.put(put_path, json=body).status_code == 200


def test_lab_settings_import_once_and_validate_updates(settings_api, monkeypatch):
    app, root = settings_api
    legacy = root / ".env"
    legacy.write_text("ROBOTCONTROL_AUTO_RECORDING_ENABLED=false\n"
                      "ROBOTCONTROL_SCHEDULER_AUTOSTART_DELAY_SECONDS=45\n", encoding="utf-8")
    monkeypatch.setenv("ROBOTCONTROL_AUTO_RECORDING_ENABLED", "true")
    base = "/api/settings/lab"
    with TestClient(app) as client:
        assert client.get(base).status_code == 200
    with TestClient(app, client=("127.0.0.1", 5000)) as client:
        first = {row["key"]: row for row in client.get(base).json()}
        assert len(first) == 5
        assert first["automatic_recording"]["value"] == "Off"
        assert first["automatic_recording"]["default"] == "On"
        assert first["scheduler_start_delay"]["value"] == "45 s"
        legacy.write_text("ROBOTCONTROL_AUTO_RECORDING_ENABLED=true\n", encoding="utf-8")
        assert client.put(base + "/missing", json={"value": "x"}).status_code == 404
        assert client.put(base + "/scheduler_start_delay", json={"value": "-1"}).status_code == 422
        invalid_db = client.put(base + "/labware_database", json={"value": "Invalid;name"})
        assert invalid_db.status_code == 422
        updated = client.put(base + "/scheduler_start_delay", json={"value": "Off"})
        assert updated.status_code == 200
        rows = {row["key"]: row["value"] for row in updated.json()}
        assert rows["automatic_recording"] == "Off"
        assert rows["scheduler_start_delay"] == "Off"
        assert lab_settings.get_setting("scheduler_start_delay") == "Off"


def test_pyhsl_picker_reads_manifest_and_preserves_settings_on_bad_input(settings_api):
    app, root = settings_api
    with TestClient(app, client=("127.0.0.1", 5000)) as client:
        api = "/api/settings/pyhsl"
        absent = client.get(api).json()
        assert absent["data_folder"] is None and absent["error"]
        install = root / "PyHSL"
        install.mkdir()
        manifest = install / "current.json"
        manifest.write_text(json.dumps({"data": str(root / "pyhsl-data")}), encoding="utf-8")
        saved = client.put(api, json={"install_folder": str(install)})
        assert saved.status_code == 200
        assert saved.json() == dict(install_folder=str(install), current_file=str(manifest),
                                    data_folder=str(root / "pyhsl-data"), error=None)
        assert client.put(api, json={"install_folder": "relative"}).status_code == 422
        assert client.get(api).json() == saved.json()
        manifest.write_text("[]", encoding="utf-8")
        assert client.get(api).json()["data_folder"] is None


def test_settings_refuse_to_overwrite_unreadable_config(settings_api):
    app, root = settings_api
    config = root / "config/lab-settings.json"
    config.parent.mkdir()
    config.write_text("{", encoding="utf-8")
    with TestClient(app, client=("127.0.0.1", 5000)) as client:
        assert client.get("/api/settings/lab").status_code == 503
        reply = client.put("/api/settings/lab/automatic_recording", json={"value": "Off"})
        assert reply.status_code == 503
        assert str(config) in reply.json()["detail"]
        assert config.read_text(encoding="utf-8") == "{"
