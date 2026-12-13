---
name: gateway-health
description: Check the health of Check Point gateways and clusters in a domain, or of one device, with chkHealth's read-only tools. Use when someone asks how the firewalls look, whether a cluster has lost a member, which gateways need attention, about SIC trust, versions, blades, interfaces, routes or BGP peers on a Check Point gateway.
---

# Check Point gateway health

Read-only. These tools cannot change a gateway, a cluster or a policy, and you
must never say or imply that something was changed, restarted or fixed.

## Steps

1. If the domain is not given, call `list_domains` and ask which one, unless
   the question clearly covers all of them (then check each).
2. Call `list_gateways(domain)`. Every device comes with an `issues` list that
   chkHealth computed: lost SIC trust on a gateway or a cluster member, a
   cluster with no communicating member, a policy package changed since its
   last install. Treat those as the findings; do not invent others.
3. For each device with issues, or the one device asked about, call
   `get_gateway(domain, name)` for members and interfaces. Call
   `get_gateway_routes` only when the question is about routing or BGP, or a
   finding points there.
4. If the question is about the management layer, or every call fails with
   `management_unreachable`, call `management_health`.

## How to answer

Lead with the count that needs attention, then one line per device with a
problem, worst first:

1. A cluster with no communicating member, or a gateway that lost SIC: no
   policy or updates can reach it.
2. A cluster member that is not communicating: the cluster has no failover
   until trust is restored.
3. A package waiting for install: the gateway is running older rules than the
   management server shows (see the `pending-installs` skill for what changed).
4. Older versions, only when asked about versions or lifecycle.

Name the member, its SIC state and what it means. Suggest the usual next step
for an engineer (for lost SIC: check reachability on TCP 18211 and the member's
state with `cphaprob stat`, then reset SIC from SmartConsole and the gateway's
`cpconfig` in an approved change), and say it is theirs to do. In a NERC CIP
environment a SIC reset or policy install on a BES Cyber System gateway is a
change under the entity's change and configuration management process.

An `error_code` in a result is a failure, not an empty answer: say what could
not be read.
