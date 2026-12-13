# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- **Demo mode:** `DEMO_MODE=true` runs the whole app on a synthetic, in-process Check Point Provider-1 for a fictional company: three domains, ten gateways and clusters (R81.10, R81.20, R82), a standby MDS, a cluster member with lost SIC, pending installs, BGP peers, and policies that trip all nine Rule Hygiene checks. No management server, API key or directory service needed; hosts are `*.demo.invalid` and any other host is refused; addresses are RFC 5737 documentation ranges. Seeds `demo-admin` and a domain-restricted `demo-analyst`, 30 days of dashboard history, and refuses admin changes and email. `docker-compose.demo.yml` serves it on `127.0.0.1:8200` with data on a tmpfs. See `docs/demo.md`.
- `CONFIG_DELTA_JOBS_FILE` and `RULE_HYGIENE_JOBS_FILE` settings for where the scheduled job lists are kept (default unchanged).
- README and `docs/features.md` now describe Rule Hygiene and Config Delta.
- **Device Review — Hardware Model charts:** Bar charts of devices by hardware model, global (all domains, under the version summary; click a bar for the device list) and per-domain (click a bar to filter the device table). Each cluster member counts as its own device (a cluster with no member list is counted as 2). Blank models are "Unknown". The version cache now also stores `hardware` and `units` per device.
- Project foundation: Flask app factory, local bcrypt auth, group-based access control
- Admin tab: user management, group management, application log viewer, settings
- Firewall gateway detail page (`/firewalls/gateway`) with four tabs: Overview, Interfaces, Routing Table, and Routing Protocols
- Gaia API integration via management server proxy — no per-gateway credentials required; uses existing CP API key
- Live interface display (physical, VLAN, bond, loopback) with link state, speed, MAC address (R80.20+; VLAN/bond requires R81.20+)
- Routing table with text search, protocol filter (Static/OSPF/BGP/Connected), sortable columns, and 100-row pagination (R81.20+)
- BGP peer summary (state, uptime, prefixes received/active) on the Routing Protocols tab (R82+)
- Version gate banners — each tab displays a clear minimum-version message when the gateway does not meet the requirement
- `GAIA_TIMEOUT` config variable (default 15 seconds) for controlling Gaia API call timeout
