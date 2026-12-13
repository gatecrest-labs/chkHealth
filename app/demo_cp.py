"""A synthetic Check Point Provider-1 (MDS) for demo mode.

:class:`DemoCPClient` is a :class:`~app.cp_client.CPClient` whose ``login``,
``logout`` and ``call`` never touch the network. ``call`` answers each
management API command the app uses (and the Gaia API commands it proxies)
from a small built-in world for the fictional Gatecrest Labs:

* three customer domains (CMAs), ten gateway and cluster objects across R81.10,
  R81.20 and R82, one cluster member that has stopped communicating;
* four policy packages whose rules trip every Rule Hygiene check;
* pending, uninstalled changes on two gateways for Config-Delta.

Every address is from the documentation ranges (192.0.2.0/24, 198.51.100.0/24,
203.0.113.0/24) and every host name ends in ``.demo.invalid``. A client for any
other host is refused before it is created, so demo mode can never contact a
real management server.

Everything here is read-only and deterministic: the same command returns the
same answer on every call, apart from timestamps that move with the clock.
"""

from __future__ import annotations

import copy
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import requests

from app.cp_client import CPAPIError, CPClient

DEMO_HOST_SUFFIX = ".demo.invalid"

MDS_PRIMARY = "mds-primary.demo.invalid"
MDS_SECONDARY = "mds-secondary.demo.invalid"
SMARTEVENT = "smartevent.demo.invalid"
MLS = "mls-1.demo.invalid"

# The secondary MDS answers logins with 403, as a real standby MDS does, so the
# dashboard shows one active and one standby management server.
_STANDBY_HOSTS = frozenset({MDS_SECONDARY})

_NS = uuid.UUID("7d3c2a51-4c1e-4d0a-9e0b-6a1f0c2d4e5f")


def is_demo_host(host: str) -> bool:
    return bool(host) and host.lower().endswith(DEMO_HOST_SUFFIX)


def _uid(*parts: str) -> str:
    return str(uuid.uuid5(_NS, "/".join(parts)))


# ── Objects ────────────────────────────────────────────────────────────────────


def _host(name: str, ip: str, comments: str = "") -> dict:
    return {"name": name, "type": "host", "ipv4-address": ip, "comments": comments}


def _net(name: str, subnet: str, bits: int, comments: str = "") -> dict:
    return {
        "name": name,
        "type": "network",
        "subnet4": subnet,
        "mask-length4": bits,
        "comments": comments,
    }


def _group(name: str, members: list[str], comments: str = "") -> dict:
    return {"name": name, "type": "group", "members": members, "comments": comments}


def _svc(name: str, proto: str, port: str) -> dict:
    return {"name": name, "type": f"service-{proto}", "port": port, "comments": ""}


def _svc_group(name: str, members: list[str]) -> dict:
    return {"name": name, "type": "service-group", "members": members, "comments": ""}


_OBJECT_LIST: list[dict] = [
    # Datacenter (HQ)
    _net("net_AppTier", "192.0.2.0", 27, "Application servers"),
    _net("net_DBTier", "192.0.2.32", 27, "Database servers"),
    _net("net_Users", "192.0.2.64", 26, "HQ user VLANs"),
    _net("net_WebTier", "192.0.2.128", 27, "Web servers"),
    _net("net_NetAdmins", "192.0.2.192", 29, "Network team jump hosts"),
    _host("h_web01", "192.0.2.130"),
    _host("h_web02", "192.0.2.131"),
    _host("h_db01", "192.0.2.40", "Primary SQL cluster listener"),
    _host("h_ftp01", "192.0.2.150", "Retired FTP server"),
    _host("h_nms01", "192.0.2.200", "Network monitoring"),
    _host("h_backup01", "192.0.2.201", "Backup media server"),
    _host("h_dns01", "192.0.2.210"),
    _host("h_dns02", "192.0.2.211"),
    _host("h_mail01", "192.0.2.220", "Outbound mail relay"),
    _host("h_callmgr", "192.0.2.230", "Voice call manager"),
    _host("h_vendor_jump", "203.0.113.10", "Vendor support jump host"),
    _group("grp_WebServers", ["h_web01", "h_web02"]),
    _group("grp_Servers", ["net_AppTier", "net_DBTier", "net_WebTier"]),
    _group("grp_NetAdmins", ["net_NetAdmins"]),
    _group("grp_Firewalls", ["h_fw_mgmt"], "Firewall management interfaces"),
    _net("h_fw_mgmt", "198.51.100.192", 26, "Firewall management range"),
    # Branches
    _net("net_BranchUsers", "198.51.100.0", 26, "Branch user VLANs"),
    _net("net_BranchPrinters", "198.51.100.64", 28),
    _net("net_BranchVoice", "198.51.100.80", 28),
    _net("net_Guest", "198.51.100.128", 26, "Guest Wi-Fi"),
    # Partners
    _net("net_PartnerA", "203.0.113.64", 27, "Partner A (fictional)"),
    _net("net_PartnerB", "203.0.113.96", 27, "Partner B (fictional)"),
    _group("grp_PartnerNets", ["net_PartnerA", "net_PartnerB"]),
    _host("h_sftp01", "203.0.113.20", "Partner file exchange"),
    _host("h_api01", "203.0.113.21", "Partner API gateway"),
    # Services
    _svc("ssh", "tcp", "22"),
    _svc("http", "tcp", "80"),
    _svc("https", "tcp", "443"),
    _svc("ftp", "tcp", "21"),
    _svc("smtp", "tcp", "25"),
    _svc("mssql", "tcp", "1433"),
    _svc("backup-agent", "tcp", "10000"),
    _svc("printer", "tcp", "9100"),
    _svc("dns", "udp", "53"),
    _svc("ntp", "udp", "123"),
    _svc("snmp", "udp", "161"),
    _svc("sip", "udp", "5060"),
    _svc_group("grp_WebBrowsing", ["http", "https"]),
]

OBJECTS: dict[str, dict] = {}
for _o in _OBJECT_LIST:
    OBJECTS[_o["name"]] = {**_o, "uid": _uid("object", _o["name"])}

# Predefined objects every real management server has.
ANY = {
    "uid": "97aeb369-9aea-11d5-bd16-0090272ccb30",
    "name": "Any",
    "type": "CpmiAnyObject",
}
ACTIONS = {
    "Accept": {
        "uid": _uid("action", "Accept"),
        "name": "Accept",
        "type": "RulebaseAction",
    },
    "Drop": {"uid": _uid("action", "Drop"), "name": "Drop", "type": "RulebaseAction"},
}
TRACKS = {
    "Log": {"uid": _uid("track", "Log"), "name": "Log", "type": "Track"},
    "None": {"uid": _uid("track", "None"), "name": "None", "type": "Track"},
}
TIME_OBJECTS = {
    "Q3-Vendor-Window": {
        "uid": _uid("time", "Q3-Vendor-Window"),
        "name": "Q3-Vendor-Window",
        "type": "time",
        "comments": "Vendor maintenance window, ended September 30",
    },
}
# A rule that still points at an object somebody deleted.
DELETED_OBJECT = {
    "uid": _uid("deleted", "h_oldapp01"),
    "name": "deleted_object",
    "type": "deleted-object",
}


def _ref(name: str) -> dict:
    if name == "Any":
        return ANY
    if name == "<deleted>":
        return DELETED_OBJECT
    obj = OBJECTS[name]
    return {"uid": obj["uid"], "name": obj["name"], "type": obj["type"]}


# ── Policy ─────────────────────────────────────────────────────────────────────
# (name, source, destination, service, action, track, enabled, hits, comments, time)
# An entry that is a plain string starts a section.

_PACKAGE_RULES: dict[str, list] = {
    "HQ_DC_Policy": [
        "Management",
        (
            "Admin SSH to firewalls",
            ["grp_NetAdmins"],
            ["grp_Firewalls"],
            ["ssh"],
            "Accept",
            "Log",
            True,
            1824,
            "",
            None,
        ),
        (
            "Monitoring SNMP",
            ["h_nms01"],
            ["grp_Firewalls"],
            ["snmp"],
            "Accept",
            "Log",
            True,
            98211,
            "",
            None,
        ),
        "Datacenter services",
        (
            "Web tier HTTPS",
            ["Any"],
            ["grp_WebServers"],
            ["https"],
            "Accept",
            "Log",
            True,
            4210877,
            "",
            None,
        ),
        (
            "App to DB",
            ["net_AppTier"],
            ["net_DBTier"],
            ["mssql"],
            "Accept",
            "Log",
            True,
            311802,
            "",
            None,
        ),
        (
            "",
            ["net_AppTier"],
            ["h_db01"],
            ["mssql"],
            "Accept",
            "Log",
            True,
            0,
            "",
            None,
        ),
        (
            "Vendor support window",
            ["h_vendor_jump"],
            ["net_AppTier"],
            ["ssh"],
            "Accept",
            "Log",
            True,
            12,
            "Ticket CHG-DEMO-2210",
            "Q3-Vendor-Window",
        ),
        (
            "Backup traffic",
            ["h_backup01"],
            ["grp_Servers"],
            ["backup-agent"],
            "Accept",
            "None",
            True,
            55093,
            "Nightly backups",
            None,
        ),
        (
            "Old FTP server",
            ["Any"],
            ["h_ftp01"],
            ["ftp"],
            "Accept",
            "Log",
            False,
            0,
            "Retired in 2025",
            None,
        ),
        (
            "Temp troubleshooting",
            ["net_AppTier"],
            ["Any"],
            ["Any"],
            "Accept",
            "Log",
            True,
            731,
            "Remove after incident INC-DEMO-0417",
            None,
        ),
        (
            "Decommissioned app",
            ["<deleted>"],
            ["net_DBTier"],
            ["https"],
            "Accept",
            "Log",
            True,
            0,
            "",
            None,
        ),
        "Cleanup",
        (
            "Cleanup rule",
            ["Any"],
            ["Any"],
            ["Any"],
            "Drop",
            "Log",
            True,
            10462291,
            "",
            None,
        ),
    ],
    "HQ_Internet_Policy": [
        (
            "Users to Internet",
            ["net_Users"],
            ["Any"],
            ["grp_WebBrowsing"],
            "Accept",
            "Log",
            True,
            8734120,
            "",
            None,
        ),
        (
            "DNS out",
            ["h_dns01", "h_dns02"],
            ["Any"],
            ["dns"],
            "Accept",
            "Log",
            True,
            2203317,
            "",
            None,
        ),
        (
            "NTP out",
            ["grp_Servers"],
            ["Any"],
            ["ntp"],
            "Accept",
            "Log",
            True,
            90211,
            "",
            None,
        ),
        (
            "Mail relay out",
            ["h_mail01"],
            ["Any"],
            ["smtp"],
            "Accept",
            "Log",
            True,
            40112,
            "",
            None,
        ),
        (
            "TEMP allow all",
            ["Any"],
            ["Any"],
            ["Any"],
            "Accept",
            "Log",
            True,
            0,
            "Added for a cutover test",
            None,
        ),
        (
            "Cleanup rule",
            ["Any"],
            ["Any"],
            ["Any"],
            "Drop",
            "Log",
            True,
            3301877,
            "",
            None,
        ),
    ],
    "Branch_Standard": [
        (
            "Branch to DC apps",
            ["net_BranchUsers"],
            ["grp_WebServers"],
            ["https"],
            "Accept",
            "Log",
            True,
            902114,
            "",
            None,
        ),
        (
            "Branch DNS",
            ["net_BranchUsers"],
            ["h_dns01", "h_dns02"],
            ["dns"],
            "Accept",
            "Log",
            True,
            410337,
            "",
            None,
        ),
        (
            "Branch printers",
            ["net_BranchUsers"],
            ["net_BranchPrinters"],
            ["printer"],
            "Accept",
            "None",
            True,
            8812,
            "",
            None,
        ),
        (
            "Guest Wi-Fi to Internet",
            ["net_Guest"],
            ["Any"],
            ["grp_WebBrowsing"],
            "Accept",
            "Log",
            True,
            1203345,
            "",
            None,
        ),
        (
            "",
            ["net_Guest"],
            ["net_BranchUsers"],
            ["Any"],
            "Drop",
            "Log",
            True,
            2211,
            "",
            None,
        ),
        (
            "VoIP to call manager",
            ["net_BranchVoice"],
            ["h_callmgr"],
            ["sip"],
            "Accept",
            "Log",
            True,
            0,
            "",
            None,
        ),
        (
            "Cleanup rule",
            ["Any"],
            ["Any"],
            ["Any"],
            "Drop",
            "Log",
            True,
            711045,
            "",
            None,
        ),
    ],
    "Extranet_Policy": [
        (
            "Partner SFTP",
            ["grp_PartnerNets"],
            ["h_sftp01"],
            ["ssh"],
            "Accept",
            "Log",
            True,
            6619,
            "",
            None,
        ),
        (
            "Partner API",
            ["grp_PartnerNets"],
            ["h_api01"],
            ["https"],
            "Accept",
            "Log",
            True,
            120554,
            "",
            None,
        ),
        (
            "Partner API (copy)",
            ["grp_PartnerNets"],
            ["h_api01"],
            ["https"],
            "Accept",
            "Log",
            True,
            0,
            "Duplicate of rule 2",
            None,
        ),
        (
            "Partner troubleshooting",
            ["grp_PartnerNets"],
            ["Any"],
            ["Any"],
            "Accept",
            "Log",
            True,
            54,
            "",
            None,
        ),
        (
            "Cleanup rule",
            ["Any"],
            ["Any"],
            ["Any"],
            "Drop",
            "Log",
            True,
            92004,
            "",
            None,
        ),
    ],
}


def _build_rulebase(package: str) -> list[dict]:
    """Return the layer's top-level rulebase: rules, some inside sections."""
    layer = f"{package} Network"
    top: list[dict] = []
    section: dict | None = None
    number = 0
    for entry in _PACKAGE_RULES[package]:
        if isinstance(entry, str):
            section = {
                "uid": _uid("section", package, entry),
                "type": "access-section",
                "name": entry,
                "rulebase": [],
            }
            top.append(section)
            continue
        name, src, dst, svc, action, track, enabled, hits, comments, time = entry
        number += 1
        rule = {
            "uid": _uid("rule", package, str(number)),
            "type": "access-rule",
            "name": name,
            "rule-number": number,
            "layer": _uid("layer", layer),
            "source": [_ref(n) for n in src],
            "destination": [_ref(n) for n in dst],
            "service": [_ref(n) for n in svc],
            "action": ACTIONS[action],
            "track": {"type": TRACKS[track], "per-session": False},
            "enabled": enabled,
            "comments": comments,
            "time": [TIME_OBJECTS[time]] if time else [ANY],
            "hits": {"value": hits, "level": "zero" if hits == 0 else "medium"},
        }
        (section["rulebase"] if section else top).append(rule)
    return top


def _flat_rules(package: str) -> list[dict]:
    out = []
    for entry in _build_rulebase(package):
        if entry["type"] == "access-section":
            out.extend(entry["rulebase"])
        else:
            out.append(entry)
    return out


_NAT_RULES: dict[str, list[tuple[str, str, str, str]]] = {
    # (original source, original destination, translated source, translated destination)
    "HQ_DC_Policy": [("Any", "h_web01", "Any", "h_web01")],
    "HQ_Internet_Policy": [("net_Users", "Any", "h_mail01", "Any")],
    "Extranet_Policy": [("grp_PartnerNets", "h_api01", "Any", "h_api01")],
}


def _nat_ref(name: str) -> dict:
    ref = dict(_ref(name)) if name != "Any" else dict(ANY)
    ip = OBJECTS.get(name, {}).get("ipv4-address")
    if ip:
        ref["ip-address"] = ip
        ref["ipv4-address"] = ip
    return ref


def _nat_rulebase(package: str) -> list[dict]:
    rules = []
    for i, (osrc, odst, tsrc, tdst) in enumerate(_NAT_RULES.get(package, []), 1):
        rules.append(
            {
                "uid": _uid("nat", package, str(i)),
                "type": "nat-rule",
                "rule-number": i,
                "method": "static",
                "enabled": True,
                "original-source": _nat_ref(osrc),
                "original-destination": _nat_ref(odst),
                "original-service": dict(ANY),
                "translated-source": _nat_ref(tsrc),
                "translated-destination": _nat_ref(tdst),
                "translated-service": dict(ANY),
                "comments": "",
            }
        )
    return rules


# ── Gateways ───────────────────────────────────────────────────────────────────

_ALL_BLADES = (
    "firewall",
    "vpn",
    "ips",
    "application-control",
    "url-filtering",
    "anti-bot",
    "anti-virus",
    "threat-emulation",
    "identity-awareness",
)
_BRANCH_BLADES = ("firewall", "vpn", "ips", "application-control", "url-filtering")
_PARTNER_BLADES = ("firewall", "vpn", "ips")


def _interfaces(spec: list[tuple[str, str, int, str]]) -> list[dict]:
    out = []
    for name, ip, bits, topology in spec:
        mask = (0xFFFFFFFF << (32 - bits)) & 0xFFFFFFFF
        octets = [str((mask >> s) & 255) for s in (24, 16, 8, 0)]
        ip_int = sum(int(o) << s for o, s in zip(ip.split("."), (24, 16, 8, 0)))
        net = ip_int & mask
        out.append(
            {
                "name": name,
                "ipv4-address": ip,
                "ipv4-mask-length": bits,
                "ipv4-network-mask": ".".join(octets),
                "subnet4": ".".join(str((net >> s) & 255) for s in (24, 16, 8, 0)),
                "network-interface-type": "ethernet",
                "topology": topology,
                "anti-spoofing": True,
                "anti-spoofing-settings": {"action": "prevent"},
                "comments": "",
            }
        )
    return out


# (domain, kind, name, mgmt ip, version, hardware, blades, package, install status,
#  interfaces, members) -- members: (name, ip, sic-state) for clusters
_DEVICES: list[dict] = [
    {
        "domain": "HQ-Datacenter",
        "kind": "cluster",
        "name": "HQ-DC-CL01",
        "ip": "198.51.100.200",
        "version": "R82",
        "hardware": "Quantum 16200",
        "blades": _ALL_BLADES,
        "package": "HQ_DC_Policy",
        "install": "not installed",
        "interfaces": [
            ("eth1", "198.51.100.200", 26, "external"),
            ("eth2", "192.0.2.1", 27, "internal"),
            ("eth3", "192.0.2.33", 27, "internal"),
            ("eth4", "192.0.2.129", 27, "internal"),
        ],
        "members": [
            ("hq-dc-fw01a", "198.51.100.201", "communicating"),
            ("hq-dc-fw01b", "198.51.100.202", "communicating"),
        ],
        "bgp": [("203.0.113.1", 64512, "Established", "41d 06:12:44", 18, 18)],
    },
    {
        "domain": "HQ-Datacenter",
        "kind": "cluster",
        "name": "HQ-INET-CL01",
        "ip": "198.51.100.205",
        "version": "R81.20",
        "hardware": "Quantum 9700",
        "blades": _ALL_BLADES,
        "package": "HQ_Internet_Policy",
        "install": "succeeded",
        "interfaces": [
            ("eth1", "203.0.113.2", 28, "external"),
            ("eth2", "192.0.2.65", 26, "internal"),
            ("Mgmt", "198.51.100.205", 26, "internal"),
        ],
        "members": [
            ("hq-inet-fw01a", "198.51.100.206", "communicating"),
            ("hq-inet-fw01b", "198.51.100.207", "not communicating"),
        ],
    },
    {
        "domain": "HQ-Datacenter",
        "kind": "gateway",
        "name": "HQ-MGMT-GW01",
        "ip": "198.51.100.210",
        "version": "R81.20",
        "hardware": "Quantum 6600",
        "blades": ("firewall", "ips"),
        "package": "HQ_DC_Policy",
        "install": "succeeded",
        "interfaces": [
            ("eth1", "198.51.100.210", 26, "external"),
            ("eth2", "192.0.2.193", 29, "internal"),
        ],
    },
    {
        "domain": "Branch-Network",
        "kind": "cluster",
        "name": "BR-HUB-CL01",
        "ip": "198.51.100.215",
        "version": "R81.20",
        "hardware": "Quantum 6900",
        "blades": _BRANCH_BLADES,
        "package": "Branch_Standard",
        "install": "succeeded",
        "interfaces": [
            ("eth1", "198.51.100.215", 26, "external"),
            ("eth2", "198.51.100.1", 26, "internal"),
        ],
        "members": [
            ("br-hub-fw01a", "198.51.100.216", "communicating"),
            ("br-hub-fw01b", "198.51.100.217", "communicating"),
        ],
    },
    {
        "domain": "Branch-Network",
        "kind": "gateway",
        "name": "BR-CHICAGO-GW01",
        "ip": "198.51.100.220",
        "version": "R81.20",
        "hardware": "Quantum Spark 1900",
        "blades": _BRANCH_BLADES,
        "package": "Branch_Standard",
        "install": "succeeded",
        "interfaces": [
            ("WAN", "198.51.100.220", 26, "external"),
            ("LAN1", "198.51.100.2", 26, "internal"),
            ("LAN2", "198.51.100.129", 26, "internal"),
        ],
    },
    {
        "domain": "Branch-Network",
        "kind": "gateway",
        "name": "BR-DENVER-GW01",
        "ip": "198.51.100.221",
        "version": "R81.10",
        "hardware": "Quantum Spark 1600",
        "blades": _BRANCH_BLADES,
        "package": "Branch_Standard",
        "install": "succeeded",
        "interfaces": [
            ("WAN", "198.51.100.221", 26, "external"),
            ("LAN1", "198.51.100.3", 26, "internal"),
        ],
    },
    {
        "domain": "Branch-Network",
        "kind": "gateway",
        "name": "BR-STPAUL-GW01",
        "ip": "198.51.100.222",
        "version": "R81.10",
        "hardware": "Quantum Spark 1600",
        "blades": _BRANCH_BLADES,
        "package": "Branch_Standard",
        "install": "not installed",
        "interfaces": [
            ("WAN", "198.51.100.222", 26, "external"),
            ("LAN1", "198.51.100.4", 26, "internal"),
            ("LAN3", "198.51.100.81", 28, "internal"),
        ],
    },
    {
        "domain": "Branch-Network",
        "kind": "gateway",
        "name": "BR-AUSTIN-GW01",
        "ip": "198.51.100.223",
        "version": "R82",
        "hardware": "Quantum Spark 1900",
        "blades": _BRANCH_BLADES,
        "package": "Branch_Standard",
        "install": "succeeded",
        "interfaces": [
            ("WAN", "198.51.100.223", 26, "external"),
            ("LAN1", "198.51.100.5", 26, "internal"),
        ],
        "bgp": [
            ("198.51.100.215", 65010, "Established", "12d 03:44:10", 6, 6),
            ("203.0.113.5", 64513, "Active", "", 0, 0),
        ],
    },
    {
        "domain": "Partner-Extranet",
        "kind": "cluster",
        "name": "PX-VPN-CL01",
        "ip": "198.51.100.230",
        "version": "R81.10",
        "hardware": "Quantum 6600",
        "blades": _PARTNER_BLADES,
        "package": "Extranet_Policy",
        "install": "succeeded",
        "interfaces": [
            ("eth1", "203.0.113.30", 28, "external"),
            ("eth2", "203.0.113.17", 28, "internal"),
        ],
        "members": [
            ("px-vpn-fw01a", "198.51.100.231", "communicating"),
            ("px-vpn-fw01b", "198.51.100.232", "communicating"),
        ],
    },
    {
        "domain": "Partner-Extranet",
        "kind": "gateway",
        "name": "PX-DMZ-GW01",
        "ip": "198.51.100.235",
        "version": "R81.20",
        "hardware": "Open server",
        "blades": _PARTNER_BLADES,
        "package": "Extranet_Policy",
        "install": "succeeded",
        "interfaces": [
            ("eth0", "198.51.100.235", 26, "external"),
            ("eth1", "203.0.113.18", 28, "internal"),
        ],
    },
]

DOMAINS: dict[str, dict] = {
    "HQ-Datacenter": {
        "comments": "Datacenter and Internet edge",
        "server": "198.51.100.11",
    },
    "Branch-Network": {"comments": "Branch offices", "server": "198.51.100.12"},
    "Partner-Extranet": {"comments": "Partner connectivity", "server": "198.51.100.13"},
}

DOMAIN_PACKAGES: dict[str, list[str]] = {
    "HQ-Datacenter": ["HQ_DC_Policy", "HQ_Internet_Policy"],
    "Branch-Network": ["Branch_Standard"],
    "Partner-Extranet": ["Extranet_Policy"],
}


def _full_device(dev: dict) -> dict:
    obj: dict = {
        "uid": _uid("device", dev["name"]),
        "name": dev["name"],
        "type": "simple-cluster" if dev["kind"] == "cluster" else "simple-gateway",
        "domain": {"name": dev["domain"], "domain-type": "domain"},
        "ipv4-address": dev["ip"],
        "version": dev["version"],
        "os-name": "Gaia",
        "hardware": dev["hardware"],
        "platform": "appliance" if dev["hardware"] != "Open server" else "open server",
        "comments": "",
        "interfaces": _interfaces(dev["interfaces"]),
        "fetch-policy": ["mds-primary"],
    }
    for blade in _ALL_BLADES + ("threat-extraction", "monitoring", "qos"):
        obj[blade] = blade in dev["blades"]
    if dev["kind"] == "cluster":
        obj["cluster-mode"] = "cluster-xl-ha"
        obj["cluster-members"] = [
            {
                "name": name,
                "uid": _uid("member", name),
                "ip-address": ip,
                "sic-state": sic,
                "sic-message": "Trust established" if sic == "communicating" else "",
                "priority": i,
            }
            for i, (name, ip, sic) in enumerate(dev["members"], 1)
        ]
    else:
        obj["sic-state"] = "communicating"
        obj["sic-name"] = f"CN={dev['name']},O=mds-primary.demo.invalid"
    return obj


def _devices(domain: str | None, kind: str) -> list[dict]:
    return [d for d in _DEVICES if d["domain"] == domain and d["kind"] == kind]


def _find_device(domain: str | None, name: str) -> dict | None:
    """A gateway, a cluster or a cluster member, by name."""
    for dev in _DEVICES:
        if dev["domain"] != domain:
            continue
        if dev["name"] == name:
            return dev
        for member, *_ in dev.get("members", []):
            if member == name:
                return dev
    return None


# ── Gaia API answers ───────────────────────────────────────────────────────────


def _gaia_supported(dev: dict) -> bool:
    # The R81.10 gateways have no Gaia API, so their Interfaces tab falls back to
    # what the management database knows (as it does for real older gateways).
    return dev["version"] != "R81.10"


def _mac(name: str, i: int) -> str:
    h = uuid.uuid5(_NS, name).hex
    return f"00:1c:7f:{h[0:2]}:{h[2:4]}:{i:02x}"


def _gaia_physical(dev: dict, target: str) -> list[dict]:
    return [
        {
            "name": name,
            "ipv4-address": ip,
            "ipv4-mask-length": bits,
            "mac-addr": _mac(target, i),
            "enabled": True,
            "status": {
                "link-state": True,
                "speed": "10000M" if "Spark" not in dev["hardware"] else "1000M",
            },
            "comments": "",
        }
        for i, (name, ip, bits, _topo) in enumerate(dev["interfaces"])
    ]


def _gaia_routes(dev: dict) -> list[dict]:
    routes = [
        {
            "dest": "0.0.0.0",
            "mask-length": 0,
            "nexthop": [{"gateway": "203.0.113.1"}],
            "ifname": dev["interfaces"][0][0],
            "type": "S",
            "metric": 0,
            "rank": 60,
        }
    ]
    for name, ip, bits, _topo in dev["interfaces"]:
        net = ".".join(ip.split(".")[:3]) + ".0"
        routes.append(
            {
                "dest": net,
                "mask-length": bits,
                "nexthop": [],
                "ifname": name,
                "type": "C",
                "metric": 0,
                "rank": 0,
            }
        )
    for i, (peer, *_rest) in enumerate(dev.get("bgp", []), 1):
        routes.append(
            {
                "dest": f"203.0.113.{32 + i * 16}",
                "mask-length": 28,
                "nexthop": [{"gateway": peer}],
                "ifname": dev["interfaces"][0][0],
                "type": "B",
                "metric": 0,
                "rank": 170,
            }
        )
    if dev["domain"] == "HQ-Datacenter":
        routes.append(
            {
                "dest": "198.51.100.0",
                "mask-length": 26,
                "nexthop": [{"gateway": "192.0.2.30"}],
                "ifname": dev["interfaces"][1][0],
                "type": "O",
                "metric": 20,
                "rank": 10,
            }
        )
    return routes


def _gaia_answer(command: str, payload: dict, domain: str | None) -> dict:
    """Answer ``gaia-api/vX.Y/<command>`` as the MDS proxy would."""
    target = payload.get("target", "")
    dev = _find_device(domain, target)
    if dev is None:
        raise CPAPIError(f"Target {target!r} not found", command, {"success": False})
    if not _gaia_supported(dev):
        raise CPAPIError(
            "Gaia API is not supported on this gateway version",
            command,
            {"success": False, "code": "generic_err_command_not_found"},
        )
    name = command.rsplit("/", 1)[-1]
    if name == "show-physical-interfaces":
        return {"objects": _gaia_physical(dev, target), "total": len(dev["interfaces"])}
    if name in (
        "show-vlan-interfaces",
        "show-bond-interfaces",
        "show-loopback-interfaces",
    ):
        return {"objects": [], "total": 0}
    if name == "show-routes":
        routes = _gaia_routes(dev)
        return {"objects": routes, "total": len(routes)}
    if name == "show-bgp-groups":
        peers = dev.get("bgp", [])
        if not peers:
            return {"objects": []}
        return {
            "objects": [
                {
                    "name": f"AS{p[1]}",
                    "type": "external",
                    "peer-as": p[1],
                    "peers": [p[0]],
                }
                for p in peers
            ]
        }
    if name == "show-bgp-summary":
        return {"peers": [{"peer": p[0], "state": p[2]} for p in dev.get("bgp", [])]}
    if name == "show-bgp-peer":
        for peer, asn, state, uptime, rcvd, active in dev.get("bgp", []):
            if peer == payload.get("peer"):
                return {
                    "peer": peer,
                    "remote-as": asn,
                    "state": state,
                    "uptime": uptime,
                    "received": {
                        "routes-received": rcvd,
                        "routes-received-active": active,
                    },
                }
        raise CPAPIError("Peer not found", command, {"success": False})
    raise CPAPIError(f"Unknown Gaia command {name!r}", command, {"success": False})


# ── Management API answers ─────────────────────────────────────────────────────


def _page(items: list, payload: dict, key: str = "objects") -> dict:
    offset = int(payload.get("offset", 0) or 0)
    limit = int(payload.get("limit", 50) or 50)
    chunk = items[offset : offset + limit]
    return {
        key: chunk,
        "from": offset + 1 if chunk else 0,
        "to": offset + len(chunk),
        "total": len(items),
    }


def _as_uid(ref):
    return ref["uid"] if isinstance(ref, dict) else ref


def _standard_rule(rule: dict, dictionary: dict) -> dict:
    """Render a rule as ``details-level: standard`` does: references by uid,
    with each referenced object listed once in ``objects-dictionary``."""
    out = dict(rule)
    for field in ("source", "destination", "service", "time"):
        refs = rule.get(field) or []
        for ref in refs:
            dictionary[ref["uid"]] = ref
        out[field] = [ref["uid"] for ref in refs]
    for field in ("action",):
        dictionary[rule[field]["uid"]] = rule[field]
        out[field] = rule[field]["uid"]
    track_type = rule["track"]["type"]
    dictionary[track_type["uid"]] = track_type
    out["track"] = {**rule["track"], "type": track_type["uid"]}
    return out


@lru_cache(maxsize=None)
def _rulebases() -> dict[str, list[dict]]:
    return {pkg: _build_rulebase(pkg) for pkg in _PACKAGE_RULES}


def _rulebase_answer(payload: dict) -> dict:
    layer = str(payload.get("name", ""))
    package = layer[: -len(" Network")] if layer.endswith(" Network") else layer
    if package not in _PACKAGE_RULES:
        raise CPAPIError(
            f"Layer {layer!r} not found", "show-access-rulebase", {"success": False}
        )
    top = copy.deepcopy(_rulebases()[package])
    level = payload.get("details-level", "standard")
    if not payload.get("show-hits"):
        for entry in top:
            for rule in entry.get("rulebase", [entry]):
                rule.pop("hits", None)
    rules_count = sum(
        len(e.get("rulebase", [])) if e["type"] == "access-section" else 1 for e in top
    )
    if level == "full":
        answer = _page(top, payload, key="rulebase")
        answer["total"] = rules_count
        return answer
    dictionary: dict = {}
    rendered = []
    for entry in top:
        if entry["type"] == "access-section":
            rendered.append(
                {
                    **entry,
                    "rulebase": [
                        _standard_rule(r, dictionary) for r in entry["rulebase"]
                    ],
                }
            )
        else:
            rendered.append(_standard_rule(entry, dictionary))
    answer = _page(rendered, payload, key="rulebase")
    answer["total"] = rules_count
    answer["objects-dictionary"] = list(dictionary.values())
    return answer


def _object_full(obj: dict) -> dict:
    out = dict(obj)
    if obj["type"] in ("group", "service-group"):
        out["members"] = [_ref(m) for m in obj["members"]]
    return out


def _where_used(uid: str, domain: str | None) -> dict:
    found = []
    for package in DOMAIN_PACKAGES.get(domain or "", []):
        for rule in _flat_rules(package):
            columns = [
                col
                for col in ("source", "destination", "service")
                if any(ref["uid"] == uid for ref in rule[col])
            ]
            if columns:
                found.append(
                    {
                        "rule": {
                            "uid": rule["uid"],
                            "name": rule["name"],
                            "domain": {"domain-type": "domain"},
                        },
                        "position": str(rule["rule-number"]),
                        "layer": {"name": f"{package} Network"},
                        "package": {"name": package, "domain": {"name": domain}},
                        "rule-columns": columns,
                    }
                )
    groups = [
        _ref(obj["name"])
        for obj in OBJECTS.values()
        if obj["type"] in ("group", "service-group")
        and any(OBJECTS.get(m, {}).get("uid") == uid for m in obj["members"])
    ]
    nat = []
    for package in DOMAIN_PACKAGES.get(domain or "", []):
        for rule in _nat_rulebase(package):
            columns = [
                col
                for col in (
                    "original-source",
                    "original-destination",
                    "translated-source",
                    "translated-destination",
                )
                if rule[col].get("uid") == uid
            ]
            if columns:
                nat.append(
                    {
                        "rule": {"uid": rule["uid"], "name": ""},
                        "position": str(rule["rule-number"]),
                        "package": {"name": package, "domain": {"name": domain}},
                        "rule-columns": columns,
                    }
                )
    return {
        "used-directly": {
            "total": len(found) + len(groups) + len(nat),
            "access-control-rules": found,
            "objects": groups,
            "nat-rules": nat,
        }
    }


def _changes(domain: str | None) -> dict:
    """``show-changes``: unpublished-to-gateway edits since the last install."""
    when = (datetime.now(timezone.utc) - timedelta(hours=5)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    sessions = {
        "HQ-Datacenter": [
            {
                "type": "access-rule",
                "name": "Temp troubleshooting",
                "operation": "modify",
                "source": "net_AppTier",
                "destination": "Any",
                "service": "Any",
                "action": "Accept",
                "comments": "Remove after incident INC-DEMO-0417",
            },
            {
                "type": "host",
                "name": "h_newapp01",
                "operation": "add",
                "ipv4-address": "192.0.2.14",
            },
            {
                "type": "service-tcp",
                "name": "app-api-8443",
                "operation": "add",
                "port": "8443",
            },
            {"type": "nat-rule", "name": "Web01 static NAT", "operation": "modify"},
        ],
        "Branch-Network": [
            {
                "type": "access-rule",
                "name": "VoIP to call manager",
                "operation": "modify",
                "source": "net_BranchVoice",
                "destination": "h_callmgr",
                "service": "sip",
                "action": "Accept",
            },
            {
                "type": "network",
                "name": "net_BranchVoice",
                "operation": "modify",
                "subnet4": "198.51.100.80",
                "ipv4-mask-length": "28",
            },
        ],
    }.get(domain or "", [])
    if not sessions:
        return {"changelog": []}
    return {
        "changelog": [
            {
                "session-name": "demo-admin@mds-primary",
                "publish-time": when,
                "changes": sessions,
            }
        ]
    }


class DemoCPClient(CPClient):
    """A CPClient answered by the synthetic Provider-1 above. Never networked."""

    def __init__(
        self, host: str, api_key: str = "", verify_ssl: bool = False, timeout: int = 30
    ):
        if not is_demo_host(host):
            raise RuntimeError(f"Demo mode refuses non-demo Check Point host {host!r}")
        super().__init__(host, api_key, verify_ssl, timeout)
        self._session = None  # never used; any attempt to reach it fails loudly

    def login(self, domain: str | None = None) -> None:
        if self.host in _STANDBY_HOSTS:
            raise requests.HTTPError("403 Client Error: Forbidden (standby MDS)")
        if domain and domain not in DOMAINS and domain.lower() != "global":
            raise CPAPIError(
                f"Domain {domain!r} not found", "login", {"success": False}
            )
        self._domain = domain
        self._sid = _uid("sid", self.host, domain or "")

    def logout(self) -> None:
        self._sid = None

    def call(self, command: str, payload: dict | None = None) -> dict:
        payload = payload or {}
        domain = self._domain
        if command.startswith("gaia-api/"):
            return _gaia_answer(command, payload, domain)
        if command == "show-api-versions":
            return {"current-version": "2.0", "supported-versions": ["1.9", "2.0"]}
        if command == "show-mdss":
            return {"name": "mds-primary", "ha-role": "active"}
        if command == "show-domains":
            items = [
                {
                    "uid": _uid("domain", name),
                    "name": name,
                    "type": "domain",
                    "comments": meta["comments"],
                    "servers": [
                        {
                            "name": f"{name.lower()}-cma",
                            "ipv4-address": meta["server"],
                            "active": True,
                        }
                    ],
                }
                for name, meta in DOMAINS.items()
            ]
            return _page(items, payload)
        if command in ("show-simple-gateways", "show-simple-clusters"):
            kind = "gateway" if command == "show-simple-gateways" else "cluster"
            devs = [_full_device(d) for d in _devices(domain, kind)]
            if payload.get("details-level") != "full":
                devs = [
                    {"uid": d["uid"], "name": d["name"], "type": d["type"]}
                    for d in devs
                ]
            return _page(devs, payload)
        if command in ("show-simple-gateway", "show-simple-cluster"):
            kind = "gateway" if command == "show-simple-gateway" else "cluster"
            for dev in _devices(domain, kind):
                if dev["name"] == payload.get("name"):
                    return _full_device(dev)
            raise CPAPIError(
                f"Object {payload.get('name')!r} not found", command, {"success": False}
            )
        if command == "show-gateways-and-servers":
            items = []
            for dev in _DEVICES:
                if dev["domain"] != domain:
                    continue
                full = _full_device(dev)
                full["policy"] = {
                    "access-policy-name": dev["package"],
                    "policy-installation-status": {
                        "overall-installation-status": dev["install"]
                    },
                }
                items.append(full)
            return _page(items, payload)
        if command == "show-packages":
            pkgs = [
                {"uid": _uid("package", p), "name": p, "type": "package"}
                for p in DOMAIN_PACKAGES.get(domain or "", [])
            ]
            return _page(pkgs, payload, key="packages")
        if command == "show-package":
            name = payload.get("name")
            if name not in DOMAIN_PACKAGES.get(domain or "", []):
                raise CPAPIError(
                    f"Package {name!r} not found", command, {"success": False}
                )
            layer = f"{name} Network"
            return {
                "name": name,
                "access-layers": [{"uid": _uid("layer", layer), "name": layer}],
            }
        if command == "show-access-rulebase":
            return _rulebase_answer(payload)
        if command == "show-nat-rulebase":
            return _page(
                _nat_rulebase(payload.get("name", "")), payload, key="rulebase"
            )
        if command == "show-objects":
            needle = str(payload.get("filter", "")).lower()
            hits = [
                _object_full(o)
                for o in OBJECTS.values()
                if needle in o["name"].lower()
                or needle in str(o.get("ipv4-address") or o.get("subnet4") or "")
            ]
            return _page(hits, payload)
        if command in ("show-group", "show-service-group"):
            obj = OBJECTS.get(payload.get("name", ""))
            if not obj or obj["type"] not in ("group", "service-group"):
                raise CPAPIError("Group not found", command, {"success": False})
            return _object_full(obj)
        if command == "show-object":
            uid = payload.get("uid")
            for obj in [*OBJECTS.values(), *TIME_OBJECTS.values(), ANY]:
                if obj["uid"] == uid:
                    return {"object": obj}
            raise CPAPIError("Object not found", command, {"success": False})
        if command == "show-times":
            return _page(list(TIME_OBJECTS.values()), payload)
        if command == "show-time":
            for obj in TIME_OBJECTS.values():
                if obj["uid"] == payload.get("uid"):
                    return obj
            raise CPAPIError("Time object not found", command, {"success": False})
        if command == "where-used":
            return _where_used(payload.get("uid", ""), domain)
        if command == "show-changes":
            return _changes(domain)
        raise CPAPIError(
            f"Demo mode does not answer {command!r}", command, {"success": False}
        )


def demo_totals() -> dict:
    """Gateway and rule counts, for seeding the dashboard's 30-day history."""
    single = sum(1 for d in _DEVICES if d["kind"] == "gateway")
    clusters = [d for d in _DEVICES if d["kind"] == "cluster"]
    members = sum(len(d["members"]) for d in clusters)
    rules = sum(len(_flat_rules(p)) for p in _PACKAGE_RULES)
    return {
        "gw_count": single + len(clusters),
        "gw_single": single,
        "gw_cluster_members": members,
        "rule_count": rules,
    }
