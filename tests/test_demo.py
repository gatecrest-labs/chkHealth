"""Demo mode: synthetic Provider-1, seeded sign-ins, blocked writes, no network."""

import socket

import pytest
import requests

from app import demo
from app.cp_client import CPAPIError
from app.demo_cp import (
    MDS_PRIMARY,
    MDS_SECONDARY,
    MLS,
    SMARTEVENT,
    DemoCPClient,
    demo_totals,
    is_demo_host,
)
from app.hygiene import CHECKS

DOC_PREFIXES = ("192.0.2.", "198.51.100.", "203.0.113.", "0.0.0.0")


# ── The synthetic backend on its own ───────────────────────────────────────────


def _client(domain=None, host=MDS_PRIMARY):
    c = DemoCPClient(host, "demo")
    c.login(domain=domain)
    return c


def test_refuses_real_hosts():
    for host in ("mds.example.com", "10.0.0.1", "demo.invalid.example.com", ""):
        with pytest.raises(RuntimeError):
            DemoCPClient(host, "x")
    assert is_demo_host("MDS-PRIMARY.demo.invalid")


def test_standby_mds_answers_403_like_a_real_one():
    with pytest.raises(requests.HTTPError, match="403"):
        _client(host=MDS_SECONDARY)


def test_domains_and_devices():
    c = _client()
    names = [d["name"] for d in c.get_domains()]
    assert names == ["HQ-Datacenter", "Branch-Network", "Partner-Extranet"]

    hq = _client("HQ-Datacenter")
    clusters = hq.get_clusters(details_level="full")
    inet = next(cl for cl in clusters if cl["name"] == "HQ-INET-CL01")
    states = {m["name"]: m["sic-state"] for m in inet["cluster-members"]}
    assert "not communicating" in states.values()

    versions = set()
    for domain in names:
        dc = _client(domain)
        for dev in dc.get_gateways("full") + dc.get_clusters("full"):
            versions.add(dev["version"])
    assert versions == {"R81.10", "R81.20", "R82"}


def test_every_address_is_a_documentation_address():
    totals = demo_totals()
    assert totals["gw_count"] == 10
    for domain in ("HQ-Datacenter", "Branch-Network", "Partner-Extranet"):
        c = _client(domain)
        for dev in c.get_gateways("full") + c.get_clusters("full"):
            ips = [dev["ipv4-address"]] + [i["ipv4-address"] for i in dev["interfaces"]]
            ips += [m["ip-address"] for m in dev.get("cluster-members", [])]
            assert all(ip.startswith(DOC_PREFIXES) for ip in ips), dev["name"]
    for obj in _client("HQ-Datacenter").get_objects(""):
        addr = obj.get("ipv4-address") or obj.get("subnet4")
        if addr:
            assert addr.startswith(DOC_PREFIXES), obj["name"]


def test_rulebase_standard_level_resolves_through_dictionary():
    c = _client("HQ-Datacenter")
    data = c.call(
        "show-access-rulebase",
        {"name": "HQ_DC_Policy Network", "details-level": "standard", "limit": 500},
    )
    names = {o["uid"]: o["name"] for o in data["objects-dictionary"]}
    first_section = data["rulebase"][0]
    assert first_section["type"] == "access-section"
    rule = first_section["rulebase"][0]
    assert all(isinstance(ref, str) and ref in names for ref in rule["source"])
    assert names[rule["action"]] == "Accept"


def test_gaia_api_missing_on_r81_10_present_on_r82():
    branch = _client("Branch-Network")
    old = branch.get_gaia_interfaces("BR-DENVER-GW01")
    assert old["gaia_available"] is False
    new = branch.get_gaia_interfaces("BR-AUSTIN-GW01")
    assert new["gaia_available"] is True and new["physical"]
    bgp = branch.get_gaia_bgp("BR-AUSTIN-GW01")
    assert {p["state"] for p in bgp["peers"]} == {"Established", "Active"}


def test_pending_changes_and_install_status():
    hq = _client("HQ-Datacenter")
    status = {g["name"]: g["install_status"] for g in hq.get_gateways_with_status()}
    assert status["HQ-DC-CL01"] == "pending"
    assert status["HQ-INET-CL01"] == "insync"
    changes = hq.get_pending_changes()
    assert changes["summary"]["access_rules"] >= 1
    assert changes["summary"]["address_objects"] >= 1


def test_unknown_command_is_an_api_error_not_a_network_call():
    with pytest.raises(CPAPIError):
        _client().call("set-access-rule", {"name": "x"})


# ── prepare_environment ────────────────────────────────────────────────────────


def test_prepare_environment_overrides_hosts_auth_and_files(tmp_path):
    env = {
        "DEMO_DATA_DIR": str(tmp_path / "d"),
        "CP_MDS_PRIMARY": "real-mds.corp.example",
        "CP_API_KEY": "real-key",
        "LDAP_ENABLED": "true",
        "SECRET_KEY": "change-me-in-production",
    }
    folder = demo.prepare_environment(env)
    assert env["CP_MDS_PRIMARY"] == MDS_PRIMARY
    assert env["CP_SE_1"] == SMARTEVENT and env["CP_MLS_1"] == MLS
    assert env["CP_API_KEY"] != "real-key"
    assert env["LDAP_ENABLED"] == "false"
    assert env["USERS_FILE"].startswith(str(folder))
    assert (
        env["SECRET_KEY"] != "change-me-in-production" and len(env["SECRET_KEY"]) == 64
    )
    # A second worker gets the same key, so sessions survive across workers.
    env2 = {"DEMO_DATA_DIR": str(tmp_path / "d")}
    demo.prepare_environment(env2)
    assert env2["SECRET_KEY"] == env["SECRET_KEY"]


def test_prepare_environment_keeps_a_real_secret_key(tmp_path):
    env = {"DEMO_DATA_DIR": str(tmp_path), "SECRET_KEY": "x" * 40}
    demo.prepare_environment(env)
    assert env["SECRET_KEY"] == "x" * 40


def test_blocked_write():
    assert demo.blocked_write("POST", "/admin/api/groups")
    assert demo.blocked_write("delete", "/admin/api/logs")
    assert demo.blocked_write("PUT", "/4tsuite/groups/x")
    assert not demo.blocked_write("GET", "/admin/api/groups")
    assert not demo.blocked_write("POST", "/api/hygiene/run")
    assert not demo.blocked_write("POST", "/login")


# ── The whole app in demo mode ────────────────────────────────────────────────


@pytest.fixture
def demo_app(tmp_path, monkeypatch):
    from app import auth, groups, host_metrics, session_pool
    from app.config import Config

    monkeypatch.setattr(auth, "USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(groups, "GROUPS_FILE", tmp_path / "groups.json")
    monkeypatch.setattr(host_metrics, "_DB_PATH", tmp_path / "metrics.db")
    for attr, value in {
        "DEMO_MODE": True,
        "CP_MDS_PRIMARY": MDS_PRIMARY,
        "CP_MDS_SECONDARY": MDS_SECONDARY,
        "CP_MDS_3": "",
        "CP_MDS_4": "",
        "CP_SE_1": SMARTEVENT,
        "CP_SE_2": "",
        "CP_MLS_1": MLS,
        "CP_MLS_2": "",
        "LDAP_ENABLED": False,
        "TACACS_ENABLED": False,
        "RADIUS_ENABLED": False,
    }.items():
        monkeypatch.setattr(Config, attr, value)

    # Any attempt to reach the network fails the test.
    def _no_network(*a, **k):
        raise AssertionError("demo mode tried to use the network")

    monkeypatch.setattr(socket, "create_connection", _no_network)
    monkeypatch.setattr(requests.Session, "post", _no_network)

    session_pool.clear_all()
    from app import create_app

    app = create_app(
        {
            "TESTING": True,
            "DEMO_MODE": True,
            "SECRET_KEY": "test-secret-key-minimum-32-chars-ok!",
            "WTF_CSRF_ENABLED": False,
        }
    )
    from app.domain_cache import refresh_domains
    from app.infra_health_cache import refresh_infra_health
    from app.pending_changes_cache import refresh_pending_status

    refresh_domains()
    refresh_infra_health()
    refresh_pending_status()
    yield app
    session_pool.clear_all()


def _sign_in(app, username):
    client = app.test_client()
    resp = client.post(
        "/login", data={"username": username, "password": demo.DEMO_PASSWORD}
    )
    assert resp.status_code == 302, resp.get_data(as_text=True)
    return client


def test_login_page_lists_demo_sign_ins(demo_app):
    body = demo_app.test_client().get("/login").get_data(as_text=True)
    assert "demo-admin" in body and "demo-analyst" in body
    assert demo.DEMO_PASSWORD in body


def test_pages_show_banner(demo_app):
    client = _sign_in(demo_app, "demo-admin")
    for path in ("/dashboard", "/firewalls", "/rule-review", "/hygiene", "/admin"):
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert "demo-banner" in resp.get_data(as_text=True), path


def test_dashboard_has_history_and_standby_mds(demo_app):
    client = _sign_in(demo_app, "demo-admin")
    summary = client.get("/api/dashboard/summary").get_json()
    assert len(summary["history"]) >= 30
    health = client.get("/api/dashboard/health").get_json()
    status = {s["host"]: s["status"] for s in health["servers"]}
    assert status[MDS_PRIMARY] == "healthy"
    assert status[MDS_SECONDARY] == "standby"
    assert status[MLS] == "healthy"


def test_hygiene_finds_every_check(demo_app):
    client = _sign_in(demo_app, "demo-admin")
    found = set()
    for domain, package in (
        ("HQ-Datacenter", "HQ_DC_Policy"),
        ("HQ-Datacenter", "HQ_Internet_Policy"),
        ("Branch-Network", "Branch_Standard"),
        ("Partner-Extranet", "Extranet_Policy"),
    ):
        resp = client.post(
            "/api/hygiene/run", json={"domain": domain, "package": package}
        )
        assert resp.status_code == 200
        found |= {f["check"] for f in resp.get_json()["findings"]}
    assert found == set(CHECKS)


def test_admin_changes_are_refused(demo_app):
    client = _sign_in(demo_app, "demo-admin")
    resp = client.post("/admin/api/groups", json={"name": "x"})
    assert resp.status_code == 403
    assert resp.get_json()["error"] == demo.BLOCKED_MESSAGE
    assert client.delete("/admin/api/logs").status_code == 403
    assert client.put("/admin/api/settings", json={}).status_code == 403
    assert client.post("/admin/api/hygiene-jobs", json={}).status_code == 403


def test_viewer_is_limited_to_two_domains(demo_app):
    client = _sign_in(demo_app, "demo-analyst")
    assert client.get("/admin").status_code in (302, 403)
    ok = client.get("/api/firewalls/gateways?domain=Branch-Network")
    assert ok.status_code == 200
    denied = client.get("/api/firewalls/gateways?domain=Partner-Extranet")
    assert denied.status_code == 403


def test_demo_refuses_email(demo_app):
    from app.smtp_client import send_email

    with pytest.raises(RuntimeError, match="Demo mode"):
        send_email("someone@example.com", "s", "<p>b</p>")


def test_seed_history_is_idempotent(demo_app):
    from app import host_metrics

    before = host_metrics.get_history(days=60)
    demo.seed_history()
    assert host_metrics.get_history(days=60) == before
