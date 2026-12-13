---
name: pending-installs
description: Show what is waiting for a Check Point policy install in a domain with chkHealth's read-only tools: which gateways are out of sync and which rule, object, NAT and service changes were made since. Use when someone asks what has not been installed yet, why a gateway shows pending, what changed in a domain recently, or wants to review changes before an install window.
---

# Check Point changes waiting for install

Read-only. You cannot install or discard anything, and must never say an
install was done. Installing policy is an engineer's step in SmartConsole in an
approved window.

## Steps

1. Ask for the domain if it is missing (`list_domains`).
2. Call `pending_installs(domain)`. It returns each gateway's install status,
   the gateways that are pending, a count of changes by kind and the changes
   themselves (default: the last 30 days).
3. If the person wants the full rule behind a change, call `get_rulebase` for
   the package.

## How to answer

Lead with which gateways are pending and their policy package. If two gateways
share a package and only one is pending, say so: an install of that package
may be due on the other as well.

List the changes grouped by kind, one line each with name and what changed.
Call out any change that would widen access once installed, such as an access
rule with Any in source, destination or service and an accept action, or a
"temp" or troubleshooting rule, and suggest the reviewer confirm it before the
install window.

End with what the engineer should check before installing: the change
request covers each change, a peer has reviewed it, and (in a NERC CIP
environment) the change is recorded under the entity's change management and
the baseline is updated afterward (CIP-010 R1).
