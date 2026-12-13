"""GET /external/api/executive/summary: the feed 4tExecutive polls."""

import pytest

TOKEN = "t" * 40
URL = "/external/api/executive/summary"


@pytest.fixture
def api_client(app_ctx):
    app_ctx.config["EXECUTIVE_API_TOKEN"] = TOKEN
    return app_ctx.test_client()


def _auth(token=TOKEN):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def caches(monkeypatch):
    """Fill every cache the summary reads, with a small made-up fleet."""
    import app.device_version_cache as versions
    import app.domain_cache as domains
    import app.infra_health_cache as infra
    import app.pending_changes_cache as pending
    import app.rule_hygiene_scheduler as hygiene
    import app.summary_job as summary

    monkeypatch.setattr(
        domains,
        "get_cached_domains",
        lambda: {"domains": [{"name": "CORP"}, {"name": "LAB"}], "status": "ok"},
    )
    gateways = {
        "CORP": {
            "status": "ok",
            "last_updated": "2026-12-13T10:00:00+00:00",
            "gateways": [
                {
                    "name": "CORP-CL",
                    "type": "simple-cluster",
                    "policy_package": "Corp",
                    "install_status": "pending",
                    "units": [
                        {"name": "CORP-CL-A", "sic_state": "communicating"},
                        {"name": "CORP-CL-B", "sic_state": "not communicating"},
                    ],
                },
                {
                    "name": "CORP-MDS",
                    "type": "checkpoint-host",
                    "install_status": "unknown",
                    "units": [{"name": "CORP-MDS", "sic_state": ""}],
                },
            ],
        },
        "LAB": {
            "status": "ok",
            "last_updated": "2026-12-13T09:30:00+00:00",
            "gateways": [
                {
                    "name": "LAB-GW",
                    "type": "simple-gateway",
                    "policy_package": "Lab",
                    "install_status": "insync",
                    "units": [{"name": "LAB-GW", "sic_state": "communicating"}],
                },
                {
                    "name": "LAB-OLD",
                    "type": "simple-gateway",
                    "policy_package": "Lab",
                    "install_status": "insync",
                    "units": [{"name": "LAB-OLD", "sic_state": ""}],
                },
            ],
        },
    }
    monkeypatch.setattr(pending, "get_cached_gateways", lambda d: gateways[d])
    monkeypatch.setattr(
        versions,
        "get_device_versions",
        lambda: {
            "status": "ok",
            "last_updated": "2026-12-13T08:00:00+00:00",
            "by_version": [
                {"version": "R81.20", "count": 3, "pct": 75.0},
                {"version": "R81.10", "count": 1, "pct": 25.0},
            ],
        },
    )
    monkeypatch.setattr(
        summary,
        "get_summary_cache",
        lambda: {"rule_count": 1234, "last_updated": "2026-12-13T07:00:00+00:00"},
    )
    monkeypatch.setattr(
        hygiene,
        "get_all_jobs",
        lambda: [
            {
                "runs": [
                    {"status": "error", "ran_at": "2026-12-13T06:00:00Z"},
                    {
                        "status": "ok",
                        "ran_at": "2026-12-12T06:00:00Z",
                        "total_findings": 40,
                    },
                ]
            },
            {
                "runs": [
                    {
                        "status": "ok",
                        "ran_at": "2026-12-11T06:00:00Z",
                        "total_findings": 2,
                    }
                ]
            },
            {"runs": []},
        ],
    )
    monkeypatch.setattr(
        infra,
        "get_infra_health",
        lambda: {
            "servers": [
                {
                    "label": "MDS Primary",
                    "type": "MDS",
                    "status": "healthy",
                    "host": "x",
                },
            ],
            "last_updated": "2026-12-13T10:05:00+00:00",
        },
    )


def test_disabled_without_a_token(app_ctx):
    app_ctx.config["EXECUTIVE_API_TOKEN"] = ""
    resp = app_ctx.test_client().get(URL, headers=_auth())
    assert resp.status_code == 503


def test_short_token_counts_as_disabled(app_ctx):
    app_ctx.config["EXECUTIVE_API_TOKEN"] = "short"
    resp = app_ctx.test_client().get(URL, headers=_auth("short"))
    assert resp.status_code == 503


def test_missing_or_wrong_token_is_401(api_client):
    assert api_client.get(URL).status_code == 401
    assert api_client.get(URL, headers=_auth("x" * 40)).status_code == 401
    assert api_client.get(URL, headers={"Authorization": TOKEN}).status_code == 401


def test_no_session_cookie_needed_and_post_refused(api_client, caches):
    assert api_client.get(URL, headers=_auth()).status_code == 200
    assert api_client.post(URL, headers=_auth()).status_code in (400, 403, 405)


def test_payload_from_caches(api_client, caches):
    resp = api_client.get(URL, headers=_auth())
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "no-store"
    body = resp.get_json()
    assert body["schema_version"] == 2
    assert body["system"] == "chkhealth"
    # Two cluster members and two gateways; the management server is left out.
    assert body["gateways_total"] == 4
    assert body["gateways_communicating"] == 2
    assert body["gateways_sic_unknown"] == 1
    assert body["gateway_sic_ok_pct"] == pytest.approx(66.7)
    assert body["sic_problems"] == [
        {"device": "CORP-CL-B", "domain": "CORP", "sic_state": "not communicating"}
    ]
    assert body["pending_install_count"] == 1
    assert body["pending_installs"][0]["gateway"] == "CORP-CL"
    assert body["domain_count"] == 2
    assert body["rule_count_total"] == 1234
    assert body["version_breakdown"] == {
        "R81.20": {"count": 3, "eol": False},
        "R81.10": {"count": 1, "eol": False},
    }
    assert body["rule_hygiene"] == {
        "rule_findings_total": 42,
        "jobs_reporting": 2,
        "collected_at": "2026-12-11T06:00:00Z",
    }
    assert body["infra"] == [
        {
            "label": "MDS Primary",
            "role": "MDS",
            "hostname": None,
            "status": "green",
            "state": "healthy",
            "ha_role": None,
            "cpu": None,
            "mem": None,
            "disk_pct": None,
            "version": None,
        }
    ]
    # The oldest domain refresh dates the gateway rollup.
    assert body["freshness"]["gateway_status"] == "2026-12-13T09:30:00+00:00"
    assert body["freshness"]["infra"] == "2026-12-13T10:05:00+00:00"


def test_cold_caches_report_none_not_zero(api_client, monkeypatch):
    import app.domain_cache as domains
    import app.pending_changes_cache as pending

    monkeypatch.setattr(
        domains, "get_cached_domains", lambda: {"domains": [{"name": "CORP"}]}
    )
    monkeypatch.setattr(
        pending,
        "get_cached_gateways",
        lambda d: {"gateways": [], "status": "empty", "last_updated": None},
    )
    body = api_client.get(URL, headers=_auth()).get_json()
    assert body["gateways_total"] is None
    assert body["pending_install_count"] is None
    assert body["gateway_sic_ok_pct"] is None
    assert body["freshness"]["gateway_status"] is None


def test_demo_gateways_report_the_lost_sic_member(monkeypatch):
    """The demo fleet's broken cluster member shows up in the feed."""
    import app.domain_cache as domains
    import app.pending_changes_cache as pending
    from app.demo_cp import MDS_PRIMARY, DemoCPClient
    from app.executive_summary import _gateway_status

    gateways = {}
    for domain in ("HQ-Datacenter", "Branch-Network", "Partner-Extranet"):
        client = DemoCPClient(MDS_PRIMARY, "demo")
        client.login(domain=domain)
        gateways[domain] = {
            "status": "ok",
            "last_updated": "2026-12-13T10:00:00+00:00",
            "gateways": client.get_gateways_with_status(),
        }
    monkeypatch.setattr(
        domains,
        "get_cached_domains",
        lambda: {"domains": [{"name": d} for d in gateways]},
    )
    monkeypatch.setattr(pending, "get_cached_gateways", lambda d: gateways[d])

    status = _gateway_status()
    assert status["gateways_total"] > 0
    assert status["sic_problems"], "demo data has a cluster member with lost SIC"
    assert (
        status["gateways_communicating"]
        == status["gateways_total"]
        - len(status["sic_problems"])
        - status["gateways_sic_unknown"]
    )
    assert status["pending_install_count"] >= 1
