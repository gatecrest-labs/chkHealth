"""Demo mode: run chkHealth on a synthetic Check Point Provider-1.

Set ``DEMO_MODE=true`` and the app needs no management server, API key,
directory service or SMTP relay:

* :func:`prepare_environment` runs from ``app.config`` before the ``Config``
  class is built. It points every Check Point host at a ``*.demo.invalid``
  name, turns external sign-in off, and moves every file the app writes
  (users, groups, settings, job lists, metrics) into a throwaway data folder.
* :mod:`app.session_pool` then hands out :class:`app.demo_cp.DemoCPClient`,
  which answers from built-in synthetic data and never opens a socket.
* :func:`activate` runs from ``create_app``: it creates the two demo sign-ins,
  a restricted viewer group, and 30 days of dashboard history.
* :func:`blocked_write` refuses admin changes, so a shared demo stays as it was
  started.

Nothing in demo mode can reach a real Check Point server: a client for any
host outside ``.demo.invalid`` is refused.
"""

from __future__ import annotations

import fcntl
import os
import secrets
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

DEMO_PASSWORD = "gatecrest-demo"
DEMO_USERS = (("demo-admin", "admin"), ("demo-analyst", "viewer"))
DEMO_GROUP = "Demo Analysts"
DEMO_GROUP_DOMAINS = ["HQ-Datacenter", "Branch-Network"]
BLOCKED_MESSAGE = (
    "Demo mode: changes are disabled. This instance runs on synthetic data."
)

_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_BLOCKED_PREFIXES = ("/admin/api/", "/4tsuite/")


def enabled(environ=os.environ) -> bool:
    return str(environ.get("DEMO_MODE", "")).strip().lower() in ("1", "true", "yes")


def data_dir(environ=os.environ) -> Path:
    return Path(
        environ.get("DEMO_DATA_DIR") or Path(tempfile.gettempdir()) / "chkhealth-demo"
    )


def _shared_secret_key(folder: Path) -> str:
    """One random key per data folder, so every gunicorn worker signs sessions
    the same way. Created once, readable only by this user."""
    path = folder / "secret_key"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_text().strip()
    with os.fdopen(fd, "w") as fh:
        key = secrets.token_hex(32)
        fh.write(key)
    return key


def prepare_environment(environ=os.environ) -> Path:
    """Rewrite the environment for demo mode. Returns the data folder."""
    from app.demo_cp import MDS_PRIMARY, MDS_SECONDARY, MLS, SMARTEVENT

    folder = data_dir(environ)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)

    secret = environ.get("SECRET_KEY", "")
    if not secret or secret == "change-me-in-production":
        environ["SECRET_KEY"] = _shared_secret_key(folder)

    environ.update(
        {
            # Check Point: synthetic hosts only, answered in-process.
            "CP_MDS_PRIMARY": MDS_PRIMARY,
            "CP_MDS_SECONDARY": MDS_SECONDARY,
            "CP_MDS_3": "",
            "CP_MDS_4": "",
            "CP_SE_1": SMARTEVENT,
            "CP_SE_2": "",
            "CP_MLS_1": MLS,
            "CP_MLS_2": "",
            "CP_MDS_PRIMARY_LABEL": "MDS Primary (demo)",
            "CP_MDS_SECONDARY_LABEL": "MDS Secondary (demo)",
            "CP_SE_1_LABEL": "SmartEvent (demo)",
            "CP_MLS_1_LABEL": "Log Server (demo)",
            "CP_API_KEY": "demo-mode-no-key",
            # Local demo accounts only.
            "LDAP_ENABLED": "false",
            "TACACS_ENABLED": "false",
            "RADIUS_ENABLED": "false",
            "TSUITE_REVOCATIONS_URL": "",
            "TSUITE_REVOCATIONS_TOKEN": "",
            "SSO_PUBLIC_KEY_PATH": str(folder / "no-sso-key.pem"),
            # Everything the app writes stays in the throwaway folder.
            "USERS_FILE": str(folder / "users.json"),
            "GROUPS_FILE": str(folder / "groups.json"),
            "APP_SETTINGS_FILE": str(folder / "app_settings.json"),
            "METRICS_DB_PATH": str(folder / "metrics.db"),
            "CONFIG_DELTA_JOBS_FILE": str(folder / "config_delta_jobs.json"),
            "RULE_HYGIENE_JOBS_FILE": str(folder / "rule_hygiene_jobs.json"),
        }
    )
    return folder


def blocked_write(method: str, path: str) -> bool:
    """True when demo mode refuses this request: an admin or 4tSuite change."""
    return method.upper() in _WRITE_METHODS and path.startswith(_BLOCKED_PREFIXES)


def activate(known_tabs) -> None:
    """Seed sign-ins, a restricted group and dashboard history (idempotent).

    Every gunicorn worker calls this at start-up against the same fresh data
    folder, so the seeding runs under a file lock, one worker at a time.
    """
    from app import auth

    folder = auth.USERS_FILE.parent
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / ".demo-seed.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            _seed(known_tabs)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _seed(known_tabs) -> None:
    from app import auth, groups

    existing = {u["username"] for u in auth.list_users()}
    for username, role in DEMO_USERS:
        if username not in existing:
            auth.add_user(username, DEMO_PASSWORD, role)

    if groups.get_group(DEMO_GROUP) is None:
        groups.create_group(
            DEMO_GROUP,
            {
                "members": ["demo-analyst"],
                "allowed_tabs": sorted(t for t in known_tabs if t != "admin"),
                "domain_restrict": True,
                "allowed_domains": DEMO_GROUP_DOMAINS,
            },
        )

    seed_history()


def seed_history(days: int = 30, today: date | None = None) -> None:
    """Give the dashboard's trend chart 30 days of believable history."""
    from app import host_metrics
    from app.demo_cp import demo_totals

    host_metrics.init_db()
    if host_metrics.get_history(days=days):
        return
    totals = demo_totals()
    today = today or datetime.now(timezone.utc).date()
    for back in range(days, 0, -1):
        day = today - timedelta(days=back)
        # Rules creep up over the month; one branch gateway arrives mid-month.
        rules = totals["rule_count"] - (back // 6)
        single = totals["gw_single"] - (1 if back > 14 else 0)
        host_metrics.upsert_summary(
            day.isoformat(),
            gw_count=single + (totals["gw_count"] - totals["gw_single"]),
            rule_count=rules,
            gw_single=single,
            gw_cluster_members=totals["gw_cluster_members"],
            collected_at=f"{day.isoformat()}T06:00:00Z",
        )
