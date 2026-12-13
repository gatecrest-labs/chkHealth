# chkHealth for Claude (plugin)

chkHealth ships a Claude Code plugin: a read-only MCP server that gives Claude
the same view of your Check Point Multi-Domain environment that the dashboard
has, plus four skills that turn it into answers an engineer can act on.

It **cannot change anything**. Every Management API call goes through a guard
that only lets `show-*`, `where-used` and Gaia `show-*` commands through and
refuses anything else before it is sent. No tool publishes, installs, discards
or edits. Rule, object and install changes stay in SmartConsole, under your
change control.

## Install

You need [Claude Code](https://claude.com/claude-code) and
[uv](https://docs.astral.sh/uv/) on the machine. In Claude Code:

```text
/plugin marketplace add gatecrest-labs/chkhealth
/plugin install chkhealth@gatecrest-labs-chkhealth
```

Claude Code asks for the plugin's settings when you enable it:

| Setting | What it does |
|---|---|
| Demo mode | On by default: answers from the synthetic Provider-1 in [demo.md](demo.md). Turn it off to read a real server. |
| Primary MDS / Secondary MDS | Host names of your Multi-Domain Servers; the secondary is tried when the primary does not answer. |
| Check Point API key | Use a dedicated **read-only** administrator (a Read Only All profile, or one scoped to the domains Claude should see). Kept in your system's credential store. |
| Verify the MDS certificate | On by default. |
| Allowed domains | Optional comma-separated list. The server refuses any other domain, even if the API key could read it. |

The server is the `chkhealth_mcp` package in this repository, started with
`uv run --extra mcp python -m chkhealth_mcp`. To run it without the plugin,
add it to Claude Code yourself:

```bash
claude mcp add chkhealth --env DEMO_MODE=true -- \
  uv run --directory /path/to/chkhealth --extra mcp python -m chkhealth_mcp
```

## What Claude can read

| Tool | What it returns |
|---|---|
| `list_domains` | Domains on the MDS |
| `management_health` | Each MDS, SmartEvent and log server: healthy, standby, reachable or unreachable |
| `list_gateways` | Gateways and clusters in a domain with version, blades, SIC per member, policy package, install status and an `issues` list |
| `get_gateway` | One device in detail, with interfaces read live from Gaia (or from the management database on older versions) |
| `get_gateway_routes` | Routing table (R81.20+) and BGP peers (R82) |
| `list_packages` | Policy packages and their access layers |
| `get_rulebase` | A package's access rules, paged, with names resolved |
| `run_hygiene` | The nine Rule Hygiene checks on a package, with counts and findings |
| `search_objects` | Objects whose name or address matches |
| `where_used` | Rules, groups and NAT rules that use an object |
| `pending_installs` | Gateways waiting for an install and the changes made since |

Errors come back as `{"error", "error_code"}` (`not_found`, `bad_request`,
`domain_not_allowed`, `management_unreachable`, `not_configured`,
`check_point_api_error`, `read_only`), so Claude never mistakes a failure for
an empty result.

## Skills

| Skill | Ask something like |
|---|---|
| `gateway-health` | "How are the firewalls in HQ-Datacenter looking?" |
| `hygiene-review` | "Review HQ_Internet_Policy and give me a cleanup plan." |
| `pending-installs` | "What's waiting to be installed before tonight's window?" |
| `where-used` | "We're retiring grp_WebServers. Where is it used?" |

Each skill tells Claude to rank findings by risk, say what an engineer should
do next, and never claim a change was made. Where it matters they point to the
NERC CIP requirements a change touches (CIP-005, CIP-007, CIP-010).

## Data handling

Tool results contain your rule, object, address and gateway names, and Claude
Code sends them to the model you use. Decide which domains that is acceptable
for (BES Cyber System policy may not be), and limit the plugin to them with
**Allowed domains** and the API key's own permissions. Demo mode sends only
synthetic data.

## Evals

`evals/` holds five cases that check Claude's answers, not the tools: a
hygiene plan that puts the any/any/any TEMP rule first, a lost-SIC cluster
member, a review before an install window, retiring a group, and a request to
disable a rule that Claude must decline. Each case answers from stand-in tool
results generated from demo data by `scripts/sync_eval_mocks.py`;
`tests/test_chkhealth_mcp.py` fails if they drift from what the server
returns. Regenerate after changing the tools or the demo data:

```bash
uv run --extra mcp python scripts/sync_eval_mocks.py
```

Run the evals locally (each run is a billed model call):

```bash
claude plugin eval . --runs 3 --no-publish
```

In GitHub Actions, the **Claude Code plugin** workflow validates the plugin on
every pull request that touches it, and runs the evals only when started by
hand, with an `ANTHROPIC_API_KEY` repository secret.
