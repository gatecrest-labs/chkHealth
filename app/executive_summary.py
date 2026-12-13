"""Fleet summary for 4tExecutive's board.

Built on request from the caches the dashboard already keeps (gateway status,
device versions, rule counts, management-server health and scheduled rule
hygiene runs), so serving it never calls the management server. Works the
same in demo mode, where those caches hold the synthetic fleet.

A value is None when its cache has not filled yet: 4tExecutive shows "No
data yet" for None, while a 0 would read as a real, healthy count.
"""

from __future__ import annotations

# 2 = the suite's contract with a top-level "freshness" map (see 4tExecutive's
# docs/integrations.md).
SCHEMA_VERSION = 2

# show-gateways-and-servers also returns management and log servers; only
# gateways and clusters carry a policy and SIC trust worth reporting.
_SERVER_TYPES = frozenset({"checkpoint-host", "cpmiclustermember"})

# Cap on per-device drill-down lists, so one bad day can't bloat the payload.
MAX_DETAILS = 50


def _is_gateway(gw: dict) -> bool:
    return str(gw.get("type", "")).lower() not in _SERVER_TYPES


def _gateway_status() -> dict:
    from app.domain_cache import get_cached_domains
    from app.pending_changes_cache import get_cached_gateways

    domains = [
        d.get("name", "") if isinstance(d, dict) else str(d)
        for d in get_cached_domains().get("domains", [])
    ]
    seen_any = False
    collected = []
    units_total = 0
    units_communicating = 0
    units_unknown = 0
    sic_problems: list[dict] = []
    pending: list[dict] = []

    for domain in filter(None, domains):
        entry = get_cached_gateways(domain)
        if entry.get("status") != "ok":
            continue
        seen_any = True
        if entry.get("last_updated"):
            collected.append(entry["last_updated"])
        for gw in entry.get("gateways", []):
            if not _is_gateway(gw):
                continue
            if gw.get("install_status") == "pending":
                pending.append(
                    {
                        "gateway": gw.get("name", ""),
                        "domain": domain,
                        "policy_package": gw.get("policy_package", ""),
                    }
                )
            for unit in gw.get("units") or [
                {"name": gw.get("name", ""), "sic_state": ""}
            ]:
                units_total += 1
                state = unit.get("sic_state", "")
                if state == "communicating":
                    units_communicating += 1
                elif not state:
                    units_unknown += 1
                else:
                    sic_problems.append(
                        {
                            "device": unit.get("name", ""),
                            "domain": domain,
                            "sic_state": state,
                        }
                    )

    if not seen_any:
        return {
            "gateways_total": None,
            "gateways_communicating": None,
            "gateways_sic_unknown": None,
            "gateway_sic_ok_pct": None,
            "pending_install_count": None,
            "sic_problems": [],
            "pending_installs": [],
            "collected_at": None,
        }
    sic_problems.sort(key=lambda d: (d["domain"], d["device"]))
    pending.sort(key=lambda d: (d["domain"], d["gateway"]))
    known = units_total - units_unknown
    sic_ok_pct = round(units_communicating / known * 100, 1) if known else None
    return {
        "gateways_total": units_total,
        "gateways_communicating": units_communicating,
        "gateways_sic_unknown": units_unknown,
        "gateway_sic_ok_pct": sic_ok_pct,
        "pending_install_count": len(pending),
        "sic_problems": sic_problems[:MAX_DETAILS],
        "pending_installs": pending[:MAX_DETAILS],
        # The oldest domain refresh is the honest age of the whole rollup.
        "collected_at": min(collected) if collected else None,
    }


def _version_breakdown() -> tuple[dict, str | None]:
    """Gaia version -> {count, eol}.

    eol is always False: chkHealth keeps no Check Point support-date table,
    and guessing one would mislabel versions. 4tExecutive highlights only
    versions flagged true, so nothing is highlighted.
    """
    from app.device_version_cache import get_device_versions

    versions = get_device_versions()
    if versions.get("status") not in ("ok", "error") or not versions.get("by_version"):
        return {}, None
    breakdown = {
        v["version"]: {"count": v["count"], "eol": False}
        for v in versions["by_version"]
        if isinstance(v.get("count"), int)
    }
    return breakdown, versions.get("last_updated")


def _rule_hygiene() -> dict | None:
    """Findings from the newest successful run of each scheduled hygiene job."""
    from app.rule_hygiene_scheduler import get_all_jobs

    totals = 0
    ran_at = []
    jobs = 0
    for job in get_all_jobs():
        latest = next((r for r in job.get("runs", []) if r.get("status") == "ok"), None)
        if latest is None:
            continue
        jobs += 1
        totals += int(latest.get("total_findings") or 0)
        ran_at.append(latest.get("ran_at"))
    if not jobs:
        return None
    return {
        "rule_findings_total": totals,
        "jobs_reporting": jobs,
        "collected_at": min(r for r in ran_at if r) if any(ran_at) else None,
    }


# The management-plane health card in 4tExecutive colors rows green, amber
# or red. A standby MDS is healthy; "reachable" means the port answered but
# the API did not.
_INFRA_STATUS = {"healthy": "green", "standby": "green", "unreachable": "red"}


def _infra() -> tuple[list[dict], str | None]:
    from app.infra_health_cache import get_infra_health

    health = get_infra_health()
    servers = [
        {
            "label": s.get("label", ""),
            "role": s.get("type", ""),
            "hostname": s.get("hostname"),
            "status": _INFRA_STATUS.get(s.get("status", ""), "amber"),
            "state": s.get("status", "unknown"),
            "ha_role": s.get("ha_role"),
            "cpu": s.get("cpu_pct"),
            "mem": s.get("mem_pct"),
            "disk_pct": None,
            "version": s.get("version"),
        }
        for s in health.get("servers", [])
    ]
    return servers, health.get("last_updated")


def _rule_count() -> tuple[int | None, str | None]:
    """Total rules from the hourly summary job, read from its history table."""
    from app.app_logger import app_log
    from app.summary_job import get_summary_cache

    try:
        summary = get_summary_cache()
    except Exception as exc:  # metrics DB not ready: report "no data", not an error
        app_log("WARN", "executive_summary", "Rule count unavailable", exc=str(exc))
        return None, None
    if summary.get("last_updated") is None:
        return None, None
    return summary.get("rule_count"), summary.get("last_updated")


def build_payload() -> dict:
    from app.domain_cache import get_cached_domains

    gateways = _gateway_status()
    versions, versions_at = _version_breakdown()
    hygiene = _rule_hygiene()
    infra, infra_at = _infra()
    rule_count, rule_count_at = _rule_count()
    domains = get_cached_domains().get("domains", [])

    return {
        "schema_version": SCHEMA_VERSION,
        "system": "chkhealth",
        "gateways_total": gateways["gateways_total"],
        "gateways_communicating": gateways["gateways_communicating"],
        "gateways_sic_unknown": gateways["gateways_sic_unknown"],
        "gateway_sic_ok_pct": gateways["gateway_sic_ok_pct"],
        "pending_install_count": gateways["pending_install_count"],
        "sic_problems": gateways["sic_problems"],
        "pending_installs": gateways["pending_installs"],
        "domain_count": len(domains) if domains else None,
        "rule_count_total": rule_count,
        "version_breakdown": versions,
        "rule_hygiene": hygiene,
        "infra": infra,
        "freshness": {
            "gateway_status": gateways["collected_at"],
            "version_breakdown": versions_at,
            "rule_count": rule_count_at,
            "rule_hygiene": hygiene["collected_at"] if hygiene else None,
            "infra": infra_at,
        },
    }
