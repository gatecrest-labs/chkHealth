# Feature Reference

## Dashboard

The Dashboard is the landing page for users with dashboard access. It shows:

- **Summary bar** — total managed gateways and total access rules across the entire managed environment (environment-wide totals, not filtered by user access). Domain-restricted viewers see the same environment-wide totals as admin users. A background job recalculates these figures every 60 minutes; values are also refreshed immediately on app startup.
- **30-day trend chart** — gateway count history stored in `metrics.db` (SQLite). One data point per day.
- **Infrastructure health cards** — live status, hostname, version, and HA role for the MDS primary and secondary servers, plus reachability for up to two log servers (MLS). Polled every 15 minutes; refreshed on startup.

### Background Jobs

| Job | Interval | Triggered on startup? |
|---|---|---|
| Summary (gateway + rule count) | 60 minutes | Yes |
| Infrastructure health | 15 minutes | Yes |
| Domain cache | 30 minutes | Yes |
| Device version cache | 60 minutes | Yes (after domain cache) |

The Dashboard shows spinners while startup jobs are still running.

---

## Firewalls

Browse all gateways and clusters managed by the MDS.

1. The page loads a list of domains visible to your account.
2. Select a domain — the gateway/cluster table loads.
3. Click a gateway or cluster row to open the gateway detail page.

### Gateway Detail Page

The detail page has four tabs:

| Tab | Content | Data Source |
|---|---|---|
| **Overview** | Name, IP, version, OS, hardware, policy, HA members, active blades | Management API (pre-loaded) |
| **Interfaces** | Physical, VLAN, bond, and loopback interfaces with IP, MAC, link state, speed | Gaia API (on demand) |
| **Routing Table** | Full active routing table with text and protocol filter, sortable columns, 100-row pagination | Gaia API (on demand) |
| **Routing Protocols** | BGP peer table (state, uptime, prefixes) | Gaia API (on demand) |

**Version requirements:**

- Interfaces (physical only): R80.20+
- Interfaces (VLAN/bond), Routing Table: R81.20+
- BGP peer details: R82+

When a gateway version does not meet the requirement for a tab, the tab displays a clear message with the minimum required version.

**Cluster behaviour:** Gaia data is fetched from the active cluster member (highest-priority member with SIC = "communicating"). The UI notes which member is being queried.

**Error handling:** If the Gaia API is unreachable (network timeout, SIC down, proxy not available), the affected tab shows an error banner with a Retry button.

Domain visibility is controlled by group membership (see [authentication.md](authentication.md)). Admins see all domains.

---

## Rule Review

View access rulebases and look up objects, interfaces, and NAT rules. All access is read-only.

### Access Rulebase

1. Select a **domain** and **policy package** — the full rulebase loads (up to 2,000 rules).
2. Each rule row shows: rule number, name, source, destination, service, action, track, enabled status, and comments.
3. Use the search box to filter rules client-side.

### Object Lookup

Enter a network object or group name to retrieve its definition. Returns all matching objects in the selected domain.

### Interface Lookup

Enter one or more IP addresses (comma-separated). Returns the gateway name, interface name, subnet, and mask for any interface in the domain that matches.

### NAT Lookup

Enter an IP address. Returns all NAT rules across all policy packages in the domain where that IP appears as the original or translated source/destination.

---

## Device Review

View Check Point gateway and cluster versions across all domains, with per-domain device details and software blade status.

### All-Domains Summary

The top of the page shows a version distribution bar chart aggregated across every domain the app can reach. This gives a quick picture of how many devices are on each version across the entire environment.

- **Total devices** and **domain count** shown in the header.
- Version bars are sorted by device count, with percentage labels.
- The cache is built in the background (60-minute interval, also triggered on startup). A "Last updated" timestamp and a manual **Refresh** button are provided.

### Per-Domain Device Table

Select a domain from the dropdown and click **Load** to retrieve that domain's devices live from the API.

Each row shows:

| Column | Content |
|---|---|
| Name | Gateway or cluster name |
| Type | `Gateway` or `Cluster` (with member count for clusters) |
| Version | Gaia / CPUSE version string |
| OS | OS name (`Gaia`, etc.) |
| Hardware | Hardware model (e.g., `5000 Appliances`) |
| Active Software Blades | List of enabled blades (Firewall, VPN, IPS, etc.) |
| Comments | Object comments from the management server |

The table can be filtered by name/version/OS or by device type using the **All Types** selector.

---

## Rule Hygiene

Pick a domain and a policy package and run any of nine checks on its access rules:

| Check | Flags |
|---|---|
| `unnamed` | rules with no name or no comment |
| `unlogged` | rules whose track is None |
| `shadow` | rules hidden by a broader rule above them |
| `disabled` | disabled rules |
| `expired` | rules limited by a time object (check whether it has expired) |
| `unhit` | rules with a zero hit count |
| `redundant` | rules that repeat the scope of an earlier rule |
| `over_permissive` | accept rules with two or more of source, destination and service set to Any |
| `broken_refs` | rules that still reference a deleted object |

Admins can schedule a run across a domain and have the findings emailed as CSV
(Admin → Hygiene jobs).

## Config Delta

Per domain, lists each gateway with its policy package and whether the
installed policy matches the database (in sync or pending). For a pending
gateway, loads the changes published since the last install, grouped into
access rules, address objects, NAT rules, services and system objects. Admins
can schedule a report by email (Admin → Config Delta jobs).

## Demo mode

`DEMO_MODE=true` runs every page above on a synthetic Provider-1. See
[demo.md](demo.md).

## 4tExecutive feed

`GET /external/api/executive/summary` gives the
[4tExecutive](https://github.com/gatecrest-labs/4tExecutive) board a fleet
summary with system `chkhealth`: gateway SIC trust, pending installs, Gaia
versions, total rules, domain count, Rule Hygiene findings from scheduled jobs
and management-server health, each with when it was collected. It reads only
the caches the dashboard already keeps, so a poll never calls the management
server. It is off until `EXECUTIVE_API_TOKEN` is set and works in demo mode.
See [api-reference.md](api-reference.md#4texecutive-feed).

## Claude plugin

A read-only MCP server (`python -m chkhealth_mcp`) and Claude Code plugin give
Claude eleven tools over the same Check Point client: domains, management
health, gateways and clusters with computed issues, interfaces, routes and BGP,
packages, the rulebase, Rule Hygiene, object search, where-used and pending
installs. A guard refuses any command that is not `show-*`, `where-used` or
Gaia `show-*` before it is sent. Four skills turn the tools into answers:
`gateway-health`, `hygiene-review`, `pending-installs` and `where-used`. See
[claude-plugin.md](claude-plugin.md).

## Admin

Admin-only tab. Accessible only to users with the `admin` role.

### User Management

- List all local users.
- Add users via the Admin page or the `manage_users.py` CLI.
- Users have a `role`: `admin` or `viewer`.

### Group Management

Groups control what viewer-role users can access.

| Group field | Type | Meaning |
|---|---|---|
| `members` | list of usernames | Who is in the group |
| `allowed_tabs` | list of tab keys | Which tabs members can see |
| `domain_restrict` | bool | If `true`, restrict to `allowed_domains`; if `false`, allow all domains |
| `allowed_domains` | list of domain names | Effective only when `domain_restrict` is `true` |

A user's effective tab access is the union of `allowed_tabs` across all groups they belong to. Domain access works the same way — if any group has `domain_restrict: false`, the user sees all domains.

Users with no group membership cannot access any tab.

### Application Logs

View, filter, and clear in-memory application logs. Log level can be changed live (TRACE / DEBUG / INFO / WARN / ERROR). Logs are in-memory only — they reset on restart.

### Settings

Key/value store for application settings, backed by `app_settings.json`. Currently empty defaults; keys written by the Admin UI persist across restarts.
