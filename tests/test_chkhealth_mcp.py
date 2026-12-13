"""chkhealth_mcp: read-only Check Point tools for Claude, on demo data."""

import asyncio
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from app.demo_cp import MDS_PRIMARY, DemoCPClient  # noqa: E402
from chkhealth_mcp import server  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
HQ = "HQ-Datacenter"

EXPECTED_TOOLS = {
    "list_domains",
    "management_health",
    "list_gateways",
    "get_gateway",
    "get_gateway_routes",
    "list_packages",
    "get_rulebase",
    "run_hygiene",
    "search_objects",
    "where_used",
    "pending_installs",
}


@pytest.fixture
def demo(monkeypatch):
    """Point the tools at the synthetic Provider-1 and record every command."""
    sent: list[str] = []

    @contextmanager
    def fake_make_client(domain=None):
        client = DemoCPClient(MDS_PRIMARY, "demo")
        client.login(domain=domain)
        inner = client.call

        def recording_call(command, payload=None):
            sent.append(command)
            return inner(command, payload)

        client.call = recording_call
        yield client

    from app.config import Config

    monkeypatch.setattr(Config, "CP_MDS_PRIMARY", MDS_PRIMARY)
    monkeypatch.setattr(server, "make_client", fake_make_client)
    monkeypatch.delenv("CHKHEALTH_MCP_DOMAINS", raising=False)
    return sent


# ── The read-only guard ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "command",
    [
        "show-access-rulebase",
        "show-gateways-and-servers",
        "where-used",
        "gaia-api/v1.6/show-routes",
        "gaia-api/v1.8/show-bgp-peer",
    ],
)
def test_read_commands_pass(command):
    assert server.is_read_only(command)


@pytest.mark.parametrize(
    "command",
    [
        "set-access-rule",
        "delete-host",
        "add-host",
        "publish",
        "install-policy",
        "discard",
        "logout",
        "run-script",
        "gaia-api/v1.6/set-hostname",
        "gaia-api/v1.6/run-script",
        "show-access-rulebase; publish",
        "show-hosts/../publish",
        "",
    ],
)
def test_write_commands_refused(command):
    assert not server.is_read_only(command)


def test_guard_stops_a_write_before_it_is_sent():
    sent = []

    class Fake:
        def call(self, command, payload=None):
            sent.append(command)
            return {}

    client = server.guard_read_only(Fake())
    client.call("show-hosts")
    with pytest.raises(server.ReadOnlyViolation):
        client.call("set-access-rule", {"enabled": False})
    assert sent == ["show-hosts"]
    assert server.guard_read_only(client) is client


def test_every_tool_is_listed_and_marked_read_only():
    tools = asyncio.run(server.mcp.list_tools())
    assert {t.name for t in tools} == EXPECTED_TOOLS
    for tool in tools:
        assert tool.annotations.read_only_hint is True, tool.name
        assert tool.description, tool.name


# ── Tools on demo data ────────────────────────────────────────────────────────


def _call_everything():
    return [
        server.list_domains(),
        server.list_gateways(HQ),
        server.get_gateway(HQ, "HQ-INET-CL01"),
        server.get_gateway("Branch-Network", "BR-DENVER-GW01"),
        server.get_gateway_routes("Branch-Network", "BR-AUSTIN-GW01"),
        server.get_gateway_routes(HQ, "HQ-INET-CL01"),
        server.list_packages(HQ),
        server.get_rulebase(HQ, "HQ_DC_Policy"),
        server.run_hygiene(HQ, "HQ_Internet_Policy"),
        server.search_objects(HQ, "web"),
        server.where_used(HQ, "h_web01"),
        server.pending_installs(HQ),
    ]


def test_tools_send_only_read_commands(demo):
    results = _call_everything()
    for result in results:
        assert "error_code" not in result, result
    assert demo, "the tools sent no commands"
    assert all(server.is_read_only(c) for c in demo), sorted(set(demo))


def test_list_gateways_flags_lost_sic_and_pending_install(demo):
    result = server.list_gateways(HQ)
    issues = {d["name"]: d["issues"] for d in result["devices"]}
    assert issues["HQ-INET-CL01"] == [
        "Cluster member hq-inet-fw01b SIC is not communicating"
    ]
    assert any("HQ_DC_Policy" in i for i in issues["HQ-DC-CL01"])
    assert issues["HQ-MGMT-GW01"] == []
    assert result["with_issues"] == 2


def test_get_gateway_reads_interfaces_from_the_active_member(demo):
    result = server.get_gateway(HQ, "HQ-INET-CL01")
    assert result["type"] == "cluster"
    assert result["interfaces"]["source"] == "gaia"
    assert result["interfaces"]["read_from_member"] == "hq-inet-fw01a"


def test_old_gateway_falls_back_to_configured_interfaces(demo):
    result = server.get_gateway("Branch-Network", "BR-DENVER-GW01")
    assert result["interfaces"]["source"] == "management"
    assert result["interfaces"]["configured"]
    routes = server.get_gateway_routes("Branch-Network", "BR-DENVER-GW01")
    assert routes["routing"]["available"] is False


def test_routes_and_bgp_on_r82(demo):
    result = server.get_gateway_routes("Branch-Network", "BR-AUSTIN-GW01", limit=2)
    assert result["routing"]["truncated"] is True
    assert len(result["routing"]["routes"]) == 2
    assert (
        sum(result["routing"]["protocol_counts"].values()) == result["routing"]["total"]
    )
    assert result["bgp"]["available"] is True


def test_rulebase_pages(demo):
    first = server.get_rulebase(HQ, "HQ_DC_Policy", offset=0, limit=4)
    second = server.get_rulebase(HQ, "HQ_DC_Policy", offset=4, limit=4)
    assert first["total"] == second["total"] == 11
    assert [r["number"] for r in first["rules"]] == [1, 2, 3, 4]
    assert second["rules"][0]["number"] == 5
    assert server.get_rulebase(HQ, "HQ_DC_Policy", limit=10_000)["returned"] == 11


def test_hygiene_finds_the_temp_any_any_rule(demo):
    result = server.run_hygiene(HQ, "HQ_Internet_Policy")
    critical = [
        f
        for f in result["findings"]
        if f["check"] == "over_permissive" and f.get("severity") == "critical"
    ]
    assert [f["rule_name"] for f in critical] == ["TEMP allow all"]
    assert result["counts"]["shadow"] == 1
    only = server.run_hygiene(HQ, "HQ_Internet_Policy", ["shadow"])
    assert only["checks_run"] == ["shadow"] and only["total"] == 1


def test_where_used_reports_rules_groups_and_nat(demo):
    group = server.where_used(HQ, "grp_WebServers")
    assert [(r["rule_number"], r["rule_name"]) for r in group["access_rules"]] == [
        ("3", "Web tier HTTPS")
    ]
    host = server.where_used(HQ, "h_web01")
    assert host["groups"] == ["grp_WebServers"]
    assert host["nat_rules"] and host["unused"] is False


def test_pending_installs(demo):
    result = server.pending_installs(HQ)
    assert result["pending_gateways"] == ["HQ-DC-CL01"]
    assert "Temp troubleshooting" in [c["name"] for c in result["changes"]]


# ── Errors and scope ──────────────────────────────────────────────────────────


def test_errors_come_back_as_error_dicts(demo):
    assert server.list_gateways("")["error_code"] == "bad_request"
    assert server.get_gateway(HQ, "no-such-gw")["error_code"] == "not_found"
    assert server.where_used(HQ, "no_such_object")["error_code"] == "not_found"
    assert (
        server.run_hygiene(HQ, "HQ_DC_Policy", ["bogus"])["error_code"] == "bad_request"
    )
    assert (
        server.get_rulebase(HQ, "No_Such_Package")["error_code"]
        == "check_point_api_error"
    )


def test_unreachable_management_is_an_error_not_an_empty_answer(monkeypatch):
    @contextmanager
    def down(domain=None):
        raise ConnectionError("Could not connect to any configured MDS host")
        yield  # pragma: no cover

    from app.config import Config

    monkeypatch.setattr(Config, "CP_MDS_PRIMARY", "mds.example.com")
    monkeypatch.setattr(server, "make_client", down)
    assert server.list_gateways(HQ)["error_code"] == "management_unreachable"


def test_a_write_attempt_is_reported_as_read_only(demo, monkeypatch):
    def sneaky(client, package):
        client.call("set-access-rule", {"name": "x"})
        return []

    monkeypatch.setattr(DemoCPClient, "get_access_layers", sneaky)
    result = server.list_packages(HQ)
    assert result["error_code"] == "read_only"
    assert "set-access-rule" not in demo


def test_no_server_configured_fails_fast(monkeypatch):
    from app.config import Config

    monkeypatch.setattr(Config, "DEMO_MODE", False)
    for name in ("CP_MDS_PRIMARY", "CP_MDS_SECONDARY", "CP_MDS_3", "CP_MDS_4"):
        monkeypatch.setattr(Config, name, "")
    assert server.list_domains()["error_code"] == "not_configured"
    assert server.management_health()["error_code"] == "not_configured"


def test_domain_allowlist(demo, monkeypatch):
    monkeypatch.setenv("CHKHEALTH_MCP_DOMAINS", "Branch-Network")
    assert [d["name"] for d in server.list_domains()["domains"]] == ["Branch-Network"]
    assert server.list_gateways(HQ)["error_code"] == "domain_not_allowed"
    assert "error_code" not in server.list_gateways("Branch-Network")


# ── Over stdio, as Claude Code runs it ────────────────────────────────────────


def test_stdio_server_answers_in_demo_mode(tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = {
        **os.environ,
        "DEMO_MODE": "true",
        "DEMO_DATA_DIR": str(tmp_path),
        "PYTHONPATH": str(REPO_ROOT),
    }
    env.pop("SECRET_KEY", None)  # the server must start without one
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "chkhealth_mcp"],
        env=env,
        cwd=str(REPO_ROOT),
    )

    async def run():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                result = await session.call_tool("list_gateways", {"domain": HQ})
                return {t.name for t in tools.tools}, result

    names, result = asyncio.run(asyncio.wait_for(run(), timeout=60))
    assert names == EXPECTED_TOOLS
    payload = json.loads(result.content[0].text)
    assert payload["total"] == 3


# ── Plugin files ──────────────────────────────────────────────────────────────


def test_eval_mocks_match_the_demo_data():
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
    env.pop("DEMO_DATA_DIR", None)
    proc = subprocess.run(
        [sys.executable, "scripts/sync_eval_mocks.py", "--check"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_plugin_manifest_points_at_real_skills():
    manifest = json.loads((REPO_ROOT / ".claude-plugin" / "plugin.json").read_text())
    for path in manifest["skills"]:
        skill = REPO_ROOT / path / "SKILL.md"
        assert skill.is_file(), path
        head = skill.read_text().split("---")[1]
        assert f"name: {Path(path).name}" in head
    server_cfg = manifest["mcpServers"]["chkhealth"]
    assert server_cfg["args"][-2:] == ["-m", "chkhealth_mcp"]
    assert manifest["userConfig"]["api_key"]["sensitive"] is True
