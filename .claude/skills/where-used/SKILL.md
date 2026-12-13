---
name: where-used
description: Find where a Check Point object (host, network, group or service) is used across a domain's rules, groups and NAT with chkHealth's read-only tools, or look objects up by name or IP. Use when someone asks where an object or IP is used, whether an object can be deleted or retired, which rules reference a server, or what object holds an address.
---

# Check Point object where-used

Read-only: you report usage; deleting or editing an object is an engineer's
change in SmartConsole.

## Steps

1. If the person gave an IP or a partial name, call
   `search_objects(domain, query)` and confirm which object they mean.
2. Call `where_used(domain, object_name)` with the exact name. It returns the
   access rules that use it directly (package, rule number, name, column), the
   groups that contain it and the NAT rules that use it.
3. When it is inside groups, call `where_used` for each group too, because a
   rule that references the group uses the object as well.

## How to answer

Start with the verdict: unused (safe to remove after the usual checks) or in
use, with the count. Then one line per rule: package, rule number and name, and
whether it appears as source, destination or service. List containing groups
and NAT rules on their own lines.

When asked about retiring an object, say what must change first (remove it
from each rule and group, update NAT) and that global (`is_global`) rules are
managed in the Global domain. Never say the object was removed.
