"""Tests for the CodeQL code-scanning fixes.

Covers: no exception text in admin API responses (app/errors.py), the login
``next`` open-redirect fix, Config-Delta task ids validated before building
file paths, and ``manage_users.py secret`` printing the key once, only on a
terminal.
"""

import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_REPO = Path(__file__).resolve().parent.parent


# ── app/errors.py ─────────────────────────────────────────────────────────────


def test_public_message_returns_message_text_only():
    from app.errors import public_message

    assert public_message(ValueError("email is required")) == "email is required"
    # str(KeyError(...)) wraps the text in quotes; the message alone has none.
    assert public_message(KeyError("Job 1 not found")) == "Job 1 not found"


def test_public_message_falls_back_when_no_text():
    from app.errors import DEFAULT_PUBLIC, public_message

    assert public_message(ValueError()) == DEFAULT_PUBLIC
    assert public_message(KeyError(42), "Not found") == "Not found"


def test_internal_error_logs_details_and_returns_fixed_text():
    from app import errors

    with patch.object(errors, "app_log") as log:
        msg = errors.internal_error(
            "unit", "Could not read it", OSError("/secret/path"), layer="L1"
        )
    assert msg.startswith("Could not read it. Details are in the server log")
    assert "/secret/path" not in msg and "OSError" not in msg
    _, kwargs = log.call_args
    assert kwargs["exc"] == "/secret/path"
    assert kwargs["exc_type"] == "OSError"
    assert kwargs["layer"] == "L1"
    assert kwargs["error_id"] in msg


# ── admin routes ──────────────────────────────────────────────────────────────


@pytest.fixture
def admin_client(app_ctx, tmp_path, monkeypatch):
    import app.auth as auth_mod
    import app.groups as groups_mod

    monkeypatch.setattr(auth_mod, "USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(groups_mod, "GROUPS_FILE", tmp_path / "groups.json")
    auth_mod.add_user("admin", "adminpass", "admin")
    client = app_ctx.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "admin"
        sess["role"] = "admin"
        sess["allowed_tabs"] = []
        sess["ad_groups"] = []
        sess["login_at"] = int(time.time())
    return client


def _csrf(client):
    with client.session_transaction() as sess:
        return sess.get("_csrf_token", "")


def test_log_level_error_shows_validator_message(admin_client):
    admin_client.get("/admin")
    r = admin_client.post(
        "/admin/api/logs/level",
        json={"level": "nope"},
        headers={"X-CSRF-Token": _csrf(admin_client)},
    )
    assert r.status_code == 400
    assert r.get_json()["error"].startswith("Invalid log level 'NOPE'")


def test_hygiene_job_validation_message_is_shown(admin_client, tmp_path, monkeypatch):
    import app.rule_hygiene_scheduler as rhs

    monkeypatch.setattr(rhs, "_JOBS_PATH", tmp_path / "rh_jobs.json")
    monkeypatch.setattr(rhs, "_scheduler", None)
    admin_client.get("/admin")
    r = admin_client.post(
        "/admin/api/hygiene-jobs",
        json={"domain": "corp"},
        headers={"X-CSRF-Token": _csrf(admin_client)},
    )
    assert r.status_code == 400
    assert r.get_json() == {"error": "email is required"}


def test_hygiene_job_not_found_message_has_no_quotes(
    admin_client, tmp_path, monkeypatch
):
    import app.rule_hygiene_scheduler as rhs

    monkeypatch.setattr(rhs, "_JOBS_PATH", tmp_path / "rh_jobs.json")
    monkeypatch.setattr(rhs, "_scheduler", None)
    admin_client.get("/admin")
    token = _csrf(admin_client)
    r = admin_client.delete(
        "/admin/api/hygiene-jobs/missing", headers={"X-CSRF-Token": token}
    )
    assert r.status_code == 404
    assert r.get_json() == {"error": "Job missing not found"}

    body = {
        "domain": "corp",
        "email": "a@b.com",
        "days_of_week": ["MON"],
        "time": "06:00",
    }
    r = admin_client.put(
        "/admin/api/hygiene-jobs/missing", json=body, headers={"X-CSRF-Token": token}
    )
    assert r.status_code == 404
    assert r.get_json() == {"error": "Job missing not found"}


def test_policy_layer_diag_hides_rulebase_exception_text(admin_client):
    client = MagicMock()

    def _call(command, payload):
        if command == "show-package":
            return {"access-layers": [{"name": "Network", "uid": "u1"}]}
        raise RuntimeError("https://mds.internal:443/web_api secret detail")

    client.call.side_effect = _call
    cm = MagicMock()
    cm.__enter__.return_value = client
    cm.__exit__.return_value = False
    with patch("app.cp_helpers.make_client", return_value=cm), patch(
        "app.decorators.check_domain_access", return_value=None
    ):
        r = admin_client.get(
            "/admin/api/diag/policy-layers?domain=corp&package=Standard"
        )
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "mds.internal" not in body and "secret detail" not in body
    err = r.get_json()["layers"][0]["rulebase_error"]
    assert err.startswith("Could not read this layer's rulebase.")
    assert "server log" in err


# ── login next redirect ───────────────────────────────────────────────────────


def _login(client, next_url):
    return client.post(
        "/login?next=" + next_url,
        data={"username": "testuser", "password": "testpass"},
    )


@pytest.mark.parametrize(
    "next_url",
    ["/\\evil.example", "\\\\evil.example", "/\\/evil.example", "//evil.example",
     "https://evil.example/", "/login"],
)
def test_login_next_never_leaves_the_site(client, next_url):
    from urllib.parse import quote, urlparse

    r = _login(client, quote(next_url, safe=""))
    assert r.status_code == 302
    location = r.headers["Location"]
    parsed = urlparse(location)
    # Whatever is left is a path on this site: no scheme, no host, one "/".
    assert not parsed.scheme and not parsed.netloc
    assert location.startswith("/") and not location.startswith("//")
    assert "\\" not in location


def test_login_next_keeps_a_same_site_path(client):
    r = _login(client, "/firewalls%3Fdomain%3Dcorp")
    assert r.status_code == 302
    assert r.headers["Location"] == "/firewalls?domain=corp"


def test_safe_redirect_rules():
    from app.routes.auth_routes import _safe_redirect

    assert _safe_redirect("/dashboard")
    # The backslash is removed, leaving a path on this site.
    assert _safe_redirect("/\\evil.example")
    assert not _safe_redirect("/\\/evil.example")
    assert not _safe_redirect("\\\\evil.example")
    assert not _safe_redirect("//evil.example")
    assert not _safe_redirect("http://evil.example")
    assert not _safe_redirect("dashboard")


# ── Config-Delta task ids ─────────────────────────────────────────────────────


def test_task_path_accepts_only_uuid_ids():
    from app.routes import config_delta_routes as cd

    tid = str(uuid.uuid4())
    path = cd._task_path(tid)
    assert path is not None
    assert path.endswith(tid + ".json")
    assert os.path.dirname(path) == os.path.realpath(cd._TASK_DIR)
    for bad in ("../../etc/passwd", "nonexistent-id", "", "..", "a/b", None):
        assert cd._task_path(bad) is None


def test_write_task_refuses_a_bad_id():
    from app.routes import config_delta_routes as cd

    with pytest.raises(ValueError):
        cd._write_task("../escape", {"status": "running"})


def test_task_round_trip(tmp_path, monkeypatch):
    from app.routes import config_delta_routes as cd

    monkeypatch.setattr(cd, "_TASK_DIR", str(tmp_path / "tasks"))
    tid = str(uuid.uuid4())
    cd._write_task(tid, {"status": "done"})
    assert cd._read_task(tid) == {"status": "done"}
    assert cd._read_task("../tasks/" + tid) is None


def test_task_endpoint_returns_404_for_traversal_id(app_ctx, tmp_path, monkeypatch):
    import app.auth as auth_mod

    monkeypatch.setattr(auth_mod, "USERS_FILE", tmp_path / "users.json")
    client = app_ctx.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "admin"
        sess["role"] = "admin"
        sess["allowed_tabs"] = ["config_delta"]
        sess["ad_groups"] = []
        sess["login_at"] = int(time.time())
    r = client.get("/api/config-delta/task/..%2F..%2Fetc%2Fpasswd")
    assert r.status_code == 404


# ── manage_users.py secret ────────────────────────────────────────────────────


def test_manage_users_secret_refuses_when_not_a_terminal():
    result = subprocess.run(
        [sys.executable, str(_REPO / "manage_users.py"), "secret"],
        capture_output=True,
        text=True,
        cwd=_REPO,
        env={**os.environ, "SECRET_KEY": "test-secret-key-for-ci"},
        timeout=60,
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert "SECRET_KEY=" not in result.stderr
    assert "not a terminal" in result.stderr


def test_manage_users_secret_prints_once_on_a_terminal(monkeypatch, capsys):
    import importlib.util

    monkeypatch.setattr(sys, "argv", ["manage_users.py", "list"])
    spec = importlib.util.spec_from_file_location(
        "manage_users_under_test", _REPO / "manage_users.py"
    )
    mod = importlib.util.module_from_spec(spec)
    with patch("app.auth.list_users", return_value=[]):
        spec.loader.exec_module(mod)
    capsys.readouterr()

    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    with patch("app.auth.generate_secret_key", return_value="k" * 48):
        mod.cmd_secret(None)
    out = capsys.readouterr().out
    assert out.count("k" * 48) == 1
    assert "SECRET_KEY=" + "k" * 48 in out
