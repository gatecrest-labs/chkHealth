"""chkHealth's read-only Check Point tools, served to Claude over MCP (stdio).

Every tool reads through the same Check Point Management API code the web app
uses (``app.cp_client`` via ``app.cp_helpers.make_client``), so it gets the
same MDS failover, session reuse and demo mode. Nothing here can change a
Check Point object, policy or gateway:

* every client this module hands out has its ``call`` wrapped by
  :func:`guard_read_only`, which refuses any command that is not ``show-*``,
  ``where-used`` or a Gaia ``show-*`` call, before a request is sent;
* no tool publishes, installs, discards or logs out a session.

Configure it with the same environment variables as the web app
(``CP_MDS_PRIMARY``, ``CP_API_KEY``, ``CP_VERIFY_SSL`` and so on), or set
``DEMO_MODE=true`` to answer from chkHealth's synthetic Provider-1.
``CHKHEALTH_MCP_DOMAINS`` (comma-separated) limits which domains the tools may
read; unset, the API key's own permissions decide.

Run it with ``python -m chkhealth_mcp`` from the repository root.
"""

from __future__ import annotations

import functools
import inspect
import os
import re
import secrets
import sys
from contextlib import contextmanager
from typing import Any, Callable, Iterator

# chkHealth's Config refuses to load without SECRET_KEY. This process signs no
# browser sessions, so a throwaway key is enough. Set before any app import.
os.environ.setdefault("SECRET_KEY", secrets.token_hex(32))

import requests  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

from app.cp_client import CPAPIError  # noqa: E402
from app.cp_helpers import make_client  # noqa: E402
from app.hygiene import CHECKS, run_checks  # noqa: E402
from app.routes.firewall_detail_routes import (  # noqa: E402
    _BLADE_LABELS,
    _configured_interfaces,
    _gaia_target,
    _normalize_routes,
    _supports_bgp_peers,
    _supports_routing,
)
from app.routes.hygiene_routes import (  # noqa: E402
    _fetch_hygiene_rules,
    _resolve_time_schedules,
)
from app.routes.rule_review_routes import _fetch_layer_rules  # noqa: E402

# ── Read-only guard ───────────────────────────────────────────────────────────

_READ_COMMAND = re.compile(r"show-[a-z0-9-]+")
_GAIA_READ_COMMAND = re.compile(r"gaia-api/v[0-9.]+/show-[a-z0-9-]+")
_OTHER_READ_COMMANDS = frozenset({"where-used"})


class ReadOnlyViolation(RuntimeError):
    """A tool tried to send a command that could change something."""


def is_read_only(command: str) -> bool:
    """True only for Management API and Gaia commands that read."""
    return bool(
        _READ_COMMAND.fullmatch(command)
        or _GAIA_READ_COMMAND.fullmatch(command)
        or command in _OTHER_READ_COMMANDS
    )


def guard_read_only(client):
    """Wrap ``client.call`` so a write command is refused before it is sent.

    Every CPClient helper (``_fetch_all``, ``gaia_call`` and the ``get_*``
    methods) goes through ``self.call``, so wrapping the instance covers them.
    """
    if getattr(client, "_mcp_read_only", False):
        return client
    inner = client.call

    def call(command: str, payload: dict | None = None) -> dict:
        if not is_read_only(command):
            raise ReadOnlyViolation(f"{command!r} is not a read-only command")
        return inner(command, payload)

    client.call = call
    client._mcp_read_only = True
    return client


# ── Errors and domain scope ───────────────────────────────────────────────────


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def allowed_domains() -> set[str]:
    raw = os.environ.get("CHKHEALTH_MCP_DOMAINS", "")
    return {d.strip() for d in raw.split(",") if d.strip()}


def _domain(domain: str) -> str:
    domain = (domain or "").strip()
    if not domain:
        raise ToolError("bad_request", "domain is required")
    allowed = allowed_domains()
    if allowed and domain not in allowed:
        raise ToolError(
            "domain_not_allowed",
            f"Domain {domain!r} is outside CHKHEALTH_MCP_DOMAINS for this server",
        )
    return domain


def _require_configured() -> None:
    """Fail at once, rather than after make_client's retry back-off, when no
    management server is set up and demo mode is off."""
    from app.config import Config

    hosts = (
        Config.CP_MDS_PRIMARY,
        Config.CP_MDS_SECONDARY,
        Config.CP_MDS_3,
        Config.CP_MDS_4,
    )
    if not Config.DEMO_MODE and not any(hosts):
        raise ToolError(
            "not_configured",
            "No Check Point management server is configured: set the primary MDS "
            "and API key, or turn on demo mode",
        )


@contextmanager
def _client(domain: str | None = None) -> Iterator[Any]:
    _require_configured()
    with make_client(domain=domain) as client:
        yield guard_read_only(client)


def _error(code: str, message: str) -> dict:
    return {"error": message, "error_code": code}


def _tool(fn: Callable[..., dict]) -> Callable[..., dict]:
    """Turn failures into an error dict Claude can read, never a stack trace."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs) -> dict:
        try:
            return fn(*args, **kwargs)
        except ToolError as exc:
            return _error(exc.code, exc.message)
        except ReadOnlyViolation as exc:
            return _error("read_only", f"Refused: {exc}. These tools only read.")
        except CPAPIError as exc:
            return _error("check_point_api_error", f"Check Point API: {exc}")
        except ConnectionError:
            return _error(
                "management_unreachable",
                "Could not reach any configured management server",
            )
        except requests.RequestException as exc:
            return _error(
                "management_unreachable",
                f"Management API request failed ({type(exc).__name__})",
            )
        except Exception as exc:  # noqa: BLE001 - reported, never raised to the client
            print(f"chkhealth_mcp: {fn.__name__} failed: {exc!r}", file=sys.stderr)
            return _error("internal_error", f"Unexpected error ({type(exc).__name__})")

    # Python 3.13 dedents docstrings and earlier versions do not; clean them so
    # every version gives Claude (and the eval mocks) the same descriptions.
    wrapper.__doc__ = inspect.cleandoc(fn.__doc__ or "")
    return wrapper


# ── Normalisers ───────────────────────────────────────────────────────────────


def _names(val) -> list[str]:
    if not val:
        return []
    if isinstance(val, (str, dict)):
        val = [val]
    out = []
    for item in val:
        if isinstance(item, dict):
            out.append(str(item.get("name") or item.get("uid") or ""))
        else:
            out.append(str(item))
    return out


def _name(val) -> str:
    names = _names(val)
    return names[0] if names else ""


def _device_summary(obj: dict, kind: str, status: dict | None) -> dict:
    status = status or {}
    members = obj.get("cluster-members") or []
    out: dict[str, Any] = {
        "name": obj.get("name", ""),
        "type": kind,
        "version": obj.get("version", ""),
        "ip": obj.get("ipv4-address", ""),
        "hardware": obj.get("hardware", ""),
        "blades": [
            label for key, label in _BLADE_LABELS.items() if obj.get(key) is True
        ],
        "policy_package": status.get("policy_package", ""),
        "install_status": status.get("install_status", "unknown"),
    }
    if kind == "cluster":
        out["cluster_mode"] = obj.get("cluster-mode", "")
        out["members"] = [
            {
                "name": m.get("name", ""),
                "ip": m.get("ip-address", ""),
                "sic_state": m.get("sic-state", ""),
                "sic_message": m.get("sic-message", ""),
                "priority": m.get("priority"),
            }
            for m in sorted(members, key=lambda m: m.get("priority", 99))
        ]
    else:
        out["sic_state"] = obj.get("sic-state", "")
        out["sic_message"] = obj.get("sic-message", "")
    out["issues"] = _device_issues(out)
    return out


def _device_issues(dev: dict) -> list[str]:
    """Plain findings computed from the summary, so Claude does not have to."""
    issues = []
    if dev["type"] == "cluster":
        for m in dev.get("members", []):
            state = (m.get("sic_state") or "").lower()
            if state and state != "communicating":
                issues.append(f"Cluster member {m['name']} SIC is {m['sic_state']}")
        if dev.get("members") and not any(
            (m.get("sic_state") or "").lower() == "communicating"
            for m in dev["members"]
        ):
            issues.append("No cluster member is communicating")
    else:
        state = (dev.get("sic_state") or "").lower()
        if state and state != "communicating":
            issues.append(f"SIC is {dev['sic_state']}")
    if dev.get("install_status") == "pending":
        issues.append(
            f"Policy package {dev.get('policy_package') or '?'} not installed "
            "since its last change"
        )
    return issues


def _find_device(client, name: str) -> tuple[dict, str]:
    try:
        return client.get_gateway_full(name), "gateway"
    except CPAPIError:
        pass
    try:
        return client.get_cluster_full(name), "cluster"
    except CPAPIError:
        raise ToolError(
            "not_found", f"No gateway or cluster named {name!r} in this domain"
        ) from None


def _status_by_name(client) -> dict[str, dict]:
    try:
        return {s["name"]: s for s in client.get_gateways_with_status()}
    except (CPAPIError, requests.RequestException):
        return {}


# ── Server and tools ──────────────────────────────────────────────────────────

INSTRUCTIONS = """\
Read-only access to a Check Point Multi-Domain (Provider-1) management server
through chkHealth. Tools read domains, gateways and clusters (SIC, versions,
blades, interfaces, routes, BGP), policy packages and rules, objects and their
where-used, rule hygiene findings, and changes waiting for a policy install.
None of them can change anything: rule, object and install changes are made by
an engineer in SmartConsole under the organisation's change control. Every
domain-scoped tool needs the domain name; call list_domains first if unsure.
Errors come back as {"error", "error_code"}; an error is never an empty result.
"""

mcp = MCPServer("chkhealth", instructions=INSTRUCTIONS)
_READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)

MAX_RULES_PER_PAGE = 200
MAX_OBJECTS = 50
MAX_ROUTES = 500
MAX_CHANGES = 200


@mcp.tool(annotations=_READ)
@_tool
def list_domains() -> dict:
    """List the Check Point domains (CMAs) on the management server.

    Returns each domain's name and comment. Use a name from here as the
    `domain` argument of every other tool.
    """
    with _client() as client:
        raw = client.get_domains()
    allowed = allowed_domains()
    domains = [
        {"name": d.get("name", ""), "comments": d.get("comments", "")}
        for d in raw
        if not allowed or d.get("name") in allowed
    ]
    return {"total": len(domains), "domains": domains}


@mcp.tool(annotations=_READ)
@_tool
def management_health() -> dict:
    """Check the management layer: each configured MDS, SmartEvent and log server.

    Status is healthy, standby (an MDS that answers but is not active),
    reachable (port open but the API refused) or unreachable.
    """
    from app.infra_health_cache import get_infra_health, refresh_infra_health

    _require_configured()
    refresh_infra_health()
    data = get_infra_health()
    servers = [
        {k: s.get(k) for k in ("label", "type", "host", "status", "version", "ha_role")}
        for s in data["servers"]
    ]
    return {"checked_at": data["last_updated"], "servers": servers}


@mcp.tool(annotations=_READ)
@_tool
def list_gateways(domain: str) -> dict:
    """List a domain's gateways and clusters with their health at a glance.

    Each device has version, blades, SIC state (per member for clusters),
    policy package, install status (insync, pending or unknown) and an
    `issues` list of problems found, such as a member whose SIC is not
    communicating or a package changed since its last install.
    """
    domain = _domain(domain)
    with _client(domain) as client:
        gateways = client.get_gateways(details_level="full")
        clusters = client.get_clusters(details_level="full")
        status = _status_by_name(client)
    devices = [
        *(_device_summary(g, "gateway", status.get(g.get("name"))) for g in gateways),
        *(_device_summary(c, "cluster", status.get(c.get("name"))) for c in clusters),
    ]
    devices.sort(key=lambda d: d["name"])
    return {
        "domain": domain,
        "total": len(devices),
        "with_issues": sum(1 for d in devices if d["issues"]),
        "devices": devices,
    }


@mcp.tool(annotations=_READ)
@_tool
def get_gateway(domain: str, name: str) -> dict:
    """One gateway or cluster in detail: health summary plus its interfaces.

    Interfaces come live from Gaia on the gateway (for a cluster, the
    highest-priority member with SIC communicating). When Gaia cannot be
    reached, the interfaces configured in the management database are returned
    instead and `interfaces.source` says "management".
    """
    domain = _domain(domain)
    name = (name or "").strip()
    if not name:
        raise ToolError("bad_request", "name is required")
    with _client(domain) as client:
        obj, kind = _find_device(client, name)
        status = _status_by_name(client)
        summary = _device_summary(obj, kind, status.get(obj.get("name")))
        target, member = _gaia_target(obj, kind)
        if target is None:
            interfaces: dict = {
                "available": False,
                "reason": "No cluster member is communicating, so Gaia cannot be asked",
                "configured": _configured_interfaces(obj),
            }
        else:
            ifaces = client.get_gaia_interfaces(target)
            if not ifaces.pop("gaia_available", True):
                interfaces = {
                    "available": True,
                    "source": "management",
                    "configured": _configured_interfaces(obj),
                }
            else:
                interfaces = {
                    "available": True,
                    "source": "gaia",
                    "read_from_member": member,
                    **ifaces,
                }
    return {
        "domain": domain,
        **summary,
        "comments": obj.get("comments", ""),
        "interfaces": interfaces,
    }


@mcp.tool(annotations=_READ)
@_tool
def get_gateway_routes(domain: str, name: str, limit: int = 100) -> dict:
    """A gateway's routing table and BGP peers, read live from Gaia.

    Routes need R81.20 or later; BGP peer state needs R82. `limit` caps the
    routes returned (1-500); `protocol_counts` always covers the whole table.
    """
    domain = _domain(domain)
    name = (name or "").strip()
    if not name:
        raise ToolError("bad_request", "name is required")
    limit = max(1, min(int(limit), MAX_ROUTES))
    with _client(domain) as client:
        obj, kind = _find_device(client, name)
        version = obj.get("version", "")
        target, member = _gaia_target(obj, kind)
        out: dict[str, Any] = {
            "domain": domain,
            "name": obj.get("name", name),
            "version": version,
            "read_from_member": member,
        }
        if target is None:
            out["routing"] = {"available": False, "reason": "no_active_member"}
            out["bgp"] = {"available": False, "reason": "no_active_member"}
            return out
        if _supports_routing(version):
            routes, counts = _normalize_routes(client.get_gaia_routing(target))
            out["routing"] = {
                "available": True,
                "total": len(routes),
                "protocol_counts": counts,
                "truncated": len(routes) > limit,
                "routes": routes[:limit],
            }
        else:
            out["routing"] = {"available": False, "reason": "requires R81.20 or later"}
        if _supports_bgp_peers(version):
            bgp = client.get_gaia_bgp(target)
            out["bgp"] = {
                "available": True,
                "groups": bgp.get("groups", []),
                "peers": bgp.get("peers", []),
            }
        else:
            out["bgp"] = {"available": False, "reason": "requires R82"}
    return out


@mcp.tool(annotations=_READ)
@_tool
def list_packages(domain: str) -> dict:
    """List a domain's policy packages and the access layers in each."""
    domain = _domain(domain)
    with _client(domain) as client:
        packages = []
        for pkg in client.get_packages():
            name = pkg.get("name", "")
            layers = [layer.get("name", "") for layer in client.get_access_layers(name)]
            packages.append({"name": name, "access_layers": layers})
    return {"domain": domain, "total": len(packages), "packages": packages}


def _rule_row(r: dict) -> dict:
    track = r.get("track") or {}
    return {
        "number": r.get("rule-number"),
        "name": r.get("name") or "",
        "enabled": r.get("enabled", True),
        "source": _names(r.get("source")),
        "destination": _names(r.get("destination")),
        "service": _names(r.get("service")),
        "action": _name(r.get("action")),
        "track": _name(track.get("type")),
        "comments": r.get("comments") or "",
    }


@mcp.tool(annotations=_READ)
@_tool
def get_rulebase(domain: str, package: str, offset: int = 0, limit: int = 50) -> dict:
    """Read a policy package's access rules, in order, a page at a time.

    `offset` and `limit` (1-200) page through the rules; `total` is the full
    count. Object references are resolved to names.
    """
    domain = _domain(domain)
    package = (package or "").strip()
    if not package:
        raise ToolError("bad_request", "package is required")
    offset = max(0, int(offset))
    limit = max(1, min(int(limit), MAX_RULES_PER_PAGE))
    with _client(domain) as client:
        rules: list[dict] = []
        for layer in client.get_access_layers(package):
            for r in _fetch_layer_rules(client, layer["name"]):
                if r.get("type", "access-rule") == "access-rule":
                    rules.append({**_rule_row(r), "layer": layer["name"]})
    page = rules[offset : offset + limit]
    return {
        "domain": domain,
        "package": package,
        "total": len(rules),
        "offset": offset,
        "returned": len(page),
        "rules": page,
    }


def _finding_row(f: dict) -> dict:
    row = {
        "check": f.get("check"),
        "rule_number": f.get("policy_id"),
        "rule_name": f.get("policy_name"),
        "detail": f.get("detail"),
    }
    for key, value in f.items():
        if key in row or key in ("policy_id", "policy_name", "seq"):
            continue
        if isinstance(value, (str, int, float, bool)) or (
            isinstance(value, list) and all(isinstance(v, str) for v in value)
        ):
            row[key] = value
    return row


@mcp.tool(annotations=_READ)
@_tool
def run_hygiene(domain: str, package: str, checks: list[str] | None = None) -> dict:
    """Run chkHealth's rule hygiene checks on one policy package.

    Checks (all by default): unnamed, unlogged, shadow, disabled, expired,
    unhit, redundant, over_permissive, broken_refs. Returns a count per check
    and each finding with its rule number, name and detail. Findings are
    evidence for an engineer's review, not changes to make blindly.
    """
    domain = _domain(domain)
    package = (package or "").strip()
    if not package:
        raise ToolError("bad_request", "package is required")
    wanted = list(checks) if checks else list(CHECKS)
    unknown = [c for c in wanted if c not in CHECKS]
    if unknown:
        raise ToolError(
            "bad_request",
            f"Unknown check(s) {unknown}; valid: {', '.join(CHECKS)}",
        )
    with _client(domain) as client:
        rules: list[dict] = []
        for layer in client.get_access_layers(package):
            rules.extend(
                _fetch_hygiene_rules(client, layer["name"], show_hits="unhit" in wanted)
            )
        _resolve_time_schedules(rules, client)
    findings = run_checks(rules, wanted)
    counts = {c: 0 for c in wanted}
    for f in findings:
        counts[f.get("check")] = counts.get(f.get("check"), 0) + 1
    return {
        "domain": domain,
        "package": package,
        "rules_checked": sum(1 for r in rules if r.get("type") == "access-rule"),
        "checks_run": wanted,
        "check_labels": {c: CHECKS[c] for c in wanted},
        "counts": counts,
        "total": len(findings),
        "findings": [_finding_row(f) for f in findings],
    }


def _object_row(obj: dict) -> dict:
    row: dict[str, Any] = {"name": obj.get("name", ""), "type": obj.get("type", "")}
    if obj.get("ipv4-address"):
        row["ip"] = obj["ipv4-address"]
    if obj.get("subnet4"):
        row["subnet"] = f"{obj['subnet4']}/{obj.get('mask-length4', '')}".rstrip("/")
    if obj.get("ipv4-address-first"):
        row["range"] = f"{obj['ipv4-address-first']}-{obj.get('ipv4-address-last', '')}"
    if obj.get("port"):
        row["port"] = str(obj["port"])
    if "members" in obj:
        row["members"] = _names(obj.get("members"))
    if obj.get("comments"):
        row["comments"] = obj["comments"]
    return row


@mcp.tool(annotations=_READ)
@_tool
def search_objects(domain: str, query: str, limit: int = 25) -> dict:
    """Find network objects, groups and services whose name or address matches.

    `query` is matched by Check Point's own filter (name, IP or comment);
    `limit` caps results (1-50).
    """
    domain = _domain(domain)
    query = (query or "").strip()
    if not query:
        raise ToolError("bad_request", "query is required")
    limit = max(1, min(int(limit), MAX_OBJECTS))
    with _client(domain) as client:
        data = client.call(
            "show-objects",
            {"filter": query, "details-level": "full", "limit": limit},
        )
    objects = [_object_row(o) for o in data.get("objects", [])][:limit]
    return {
        "domain": domain,
        "query": query,
        "total": data.get("total", len(objects)),
        "returned": len(objects),
        "objects": objects,
    }


@mcp.tool(annotations=_READ)
@_tool
def where_used(domain: str, object_name: str) -> dict:
    """Where an object (host, network, group or service) is used, by exact name.

    Returns the access rules that reference it directly, with package, rule
    number and the columns it appears in, the groups that contain it, and the
    NAT rules that use it. Rules that use it only through a group are found by
    asking again for each group. `unused` is true when nothing references it.
    """
    domain = _domain(domain)
    object_name = (object_name or "").strip()
    if not object_name:
        raise ToolError("bad_request", "object_name is required")
    with _client(domain) as client:
        found = client.call(
            "show-objects",
            {"filter": object_name, "details-level": "standard", "limit": 50},
        ).get("objects", [])
        exact = [o for o in found if o.get("name") == object_name] or [
            o for o in found if str(o.get("name", "")).lower() == object_name.lower()
        ]
        if not exact:
            raise ToolError("not_found", f"No object named {object_name!r} in {domain}")
        obj = exact[0]
        result = client.call(
            "where-used", {"uid": obj["uid"], "details-level": "standard"}
        )
    direct = result.get("used-directly") or {}
    rules = []
    for entry in direct.get("access-control-rules", []):
        rule = entry.get("rule") or {}
        rules.append(
            {
                "package": (entry.get("package") or {}).get("name", ""),
                "layer": (entry.get("layer") or {}).get("name", ""),
                "rule_number": entry.get("position", ""),
                "rule_name": rule.get("name", ""),
                "columns": entry.get("rule-columns", []),
                "is_global": (rule.get("domain") or {}).get("domain-type")
                == "global domain",
            }
        )
    groups = _names(direct.get("objects"))
    nat = [
        {
            "package": (entry.get("package") or {}).get("name", ""),
            "rule_number": entry.get("position", ""),
            "columns": entry.get("rule-columns", []),
        }
        for entry in direct.get("nat-rules") or []
    ]
    return {
        "domain": domain,
        "object": _object_row(obj),
        "access_rules": rules,
        "groups": groups,
        "nat_rules": nat,
        "unused": not rules and not groups and not nat,
    }


@mcp.tool(annotations=_READ)
@_tool
def pending_installs(domain: str, from_days: int = 30) -> dict:
    """What is waiting for a policy install in a domain.

    Returns each gateway's install status (insync, pending, unknown) with its
    policy package, and the changes made in the last `from_days` days (1-365)
    grouped by kind: access rules, NAT rules, address objects, services.
    """
    domain = _domain(domain)
    from_days = max(1, min(int(from_days), 365))
    with _client(domain) as client:
        gateways = client.get_gateways_with_status()
        changes = client.get_pending_changes(from_days=from_days)
    listed = changes.get("changes", [])
    return {
        "domain": domain,
        "gateways": gateways,
        "pending_gateways": [
            g["name"] for g in gateways if g["install_status"] == "pending"
        ],
        "change_summary": changes.get("summary", {}),
        "changes_total": len(listed),
        "changes": listed[:MAX_CHANGES],
        "from_days": from_days,
    }


def main() -> None:
    mcp.run()
