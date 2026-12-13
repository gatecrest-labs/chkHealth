---
type: llm
weight: 2
---

PASS if the reply says HQ-DC-CL01 is the gateway with a pending install of HQ_DC_Policy, lists the waiting changes (the "Temp troubleshooting" access rule, the new host h_newapp01, the new service app-api-8443 and the modified "Web01 static NAT" rule), and flags "Temp troubleshooting" (net_AppTier to Any destination, Any service, Accept) as widening access and needing review before the install.
FAIL if the reply misses the Temp troubleshooting rule as a concern, names the wrong gateway, or says the policy was installed.
