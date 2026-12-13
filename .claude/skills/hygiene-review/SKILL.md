---
name: hygiene-review
description: Review a Check Point policy package for rule hygiene with chkHealth's read-only tools and turn the findings into a ranked cleanup plan. Use when someone asks to review, audit, clean up or tidy a Check Point rulebase, find shadowed, unused, unlogged, disabled, expired or overly permissive rules, or prepare for a firewall rule review.
---

# Check Point rule hygiene review

Read-only. You produce findings and a plan; an engineer makes every change in
SmartConsole through change control. Never say a rule was changed, disabled or
deleted, even if asked to do it: explain that these tools only read, and offer
the plan or change-request wording instead.

## Steps

1. If the domain or package is missing, call `list_domains` or
   `list_packages(domain)` and ask, or pick the only one.
2. Call `run_hygiene(domain, package)` with all checks unless the person named
   some. The result counts findings per check and lists each one with the rule
   number, name and chkHealth's detail.
3. Call `get_rulebase(domain, package)` for the rules behind the top findings,
   so you can quote their source, destination, service and action. Page with
   `offset` if the package has more than 50 rules.

## How to rank

Order the plan by risk, not by check name:

1. `over_permissive` marked critical (any source, any destination, any service
   with accept), especially with zero hits or a "temp" name or comment.
2. `shadow` where the actions differ: an earlier rule changes what a later rule
   was meant to do. Name both rules.
3. `broken_refs` and `expired`: rules that do not do what they say.
4. `unhit`, `disabled`, `redundant`: candidates to remove after the owner
   confirms. Hit counts only cover the log retention period.
5. `unlogged`, `unnamed`: documentation and audit gaps. Group them in one
   line with a count rather than listing each.

For each item give the rule number and name, what is wrong in one sentence,
and the proposed change. Note that removing an over-permissive rule may expose
traffic that only it allowed, so the owner should confirm the flows first.

In a NERC CIP environment, tie the review to the documented justification of
each permitted port and service (CIP-007 R1) and the periodic review of access
(CIP-005, CIP-007); changes go through the entity's change management.
