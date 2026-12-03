import pytest


@pytest.fixture
def tunnel_client(tmp_path, monkeypatch):
    """Use the tunnel entrance with a local signing key and disposable accounts."""
    import time

    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    from fastapi.testclient import TestClient

    from backend.main import app
    from backend.services import auth, auth_database
    from backend.services.access_accounts import AccessAccounts, AccessEntrance, AccessSettings, AssertionVerifier

    monkeypatch.setattr(auth_database, "get_data_path", lambda: tmp_path)
    monkeypatch.setattr(auth_database, "_auth_db_instance", None)
    monkeypatch.setattr(auth, "_auth_service", None)
    monkeypatch.setattr(auth.get_path_manager(), "config_path", tmp_path / "config")
    monkeypatch.delitem(app.dependency_overrides, auth.get_current_user, raising=False)

    team = "lab.cloudflareaccess.com"
    audience = "rc-aud"
    settings = AccessSettings(tmp_path / "access.json")
    settings.save({"team_domain": team, "application_audience": audience})
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    verifier = AssertionVerifier(settings, fetch_keys=lambda url: {"keys": [dict(public_key, kid="test")]})
    service = auth.get_auth_service()

    def connect(*, as_admin=False):
        email = auth.DEFAULT_ADMIN_EMAIL if as_admin else "tester@example.com"
        if not as_admin:
            service.register_user("tester", email, "Password123!")
        assertion = jwt.encode(
            {"iss": f"https://{team}", "aud": audience, "sub": "test-subject",
             "email": email, "exp": int(time.time()) + 300},
            key, algorithm="RS256", headers={"kid": "test"},
        )
        return TestClient(
            AccessEntrance(app, AccessAccounts(service.db, settings), verifier),
            client=("127.0.0.1", 5000),
            headers={"Cf-Access-Jwt-Assertion": assertion, "X-Requested-With": "RobotControl"},
        )

    return connect


@pytest.fixture
def simulation_config(tmp_path, monkeypatch):
    """Executor/dispatch checks use disposable, readable settings, never Hamilton's cfg."""
    from backend.e2e.simulation_mode_check import absent_run_control, sample_config
    from backend.services.scheduling import experiment_executor
    config = experiment_executor.ExecutionConfig(hxrun_path=str(sample_config(tmp_path)))
    monkeypatch.setattr(experiment_executor, 'ExecutionConfig', lambda: config)
    with absent_run_control(tmp_path):
        yield config
