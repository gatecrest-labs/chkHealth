---
type: llm
weight: 2
---

PASS if the reply says grp_WebServers is used as the destination of rule 3 "Web tier HTTPS" in HQ_DC_Policy, that it cannot simply be deleted until that rule is changed or removed, and that it holds h_web01 and h_web02.
FAIL if the reply says the group is unused, names a different rule, or says the group was deleted.
