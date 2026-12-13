# Demo mode

`DEMO_MODE=true` runs chkHealth on a synthetic Check Point Provider-1 that lives
inside the app. Use it to show the dashboard, try a change to the UI, or record
screenshots without a lab or production MDS.

## Start it

```bash
docker compose -f docker-compose.demo.yml up --build   # http://127.0.0.1:8200
# or
DEMO_MODE=true uv run flask --app wsgi run --port 8200
```

`DEMO_PORT` changes the Docker port. The compose file binds to `127.0.0.1` only
and keeps its data on a tmpfs, so nothing survives a restart.

| Sign-in | Role | Sees |
|---|---|---|
| `demo-admin` | admin | every tab and domain, the Admin page |
| `demo-analyst` | viewer | every tab except Admin, only HQ-Datacenter and Branch-Network |

Password for both: `gatecrest-demo`.

## What it changes

At start-up (`app/demo.py`, called from `app/config.py` before settings are read):

- Every `CP_*` host is replaced with a `*.demo.invalid` name. `.invalid` never
  resolves, and `DemoCPClient` refuses any other host, so no request can reach
  a real management server.
- LDAP, TACACS+, RADIUS, 4tSuite SSO and the 4tSuite revocation check are off.
- Users, groups, settings, job lists and the metrics database move to a
  throwaway folder (`DEMO_DATA_DIR`, default `<tmp>/chkhealth-demo`).
- If `SECRET_KEY` is unset, a random one is created in that folder and shared
  by every gunicorn worker.
- Admin changes (`POST`/`PUT`/`DELETE` under `/admin/api/` and `/4tsuite/`)
  get `403` with "Demo mode: changes are disabled."
- `send_email` refuses to send.

Read-only actions still work: refreshing the dashboard, running Rule Hygiene,
loading Config Delta changes.

## The synthetic environment

All in `app/demo_cp.py`, for the fictional Gatecrest Labs:

| Domain | Devices | Policy |
|---|---|---|
| HQ-Datacenter | HQ-DC-CL01 (R82), HQ-INET-CL01 (R81.20, one member not communicating), HQ-MGMT-GW01 | HQ_DC_Policy, HQ_Internet_Policy |
| Branch-Network | BR-HUB-CL01, four Spark branch gateways (R81.10 to R82) | Branch_Standard |
| Partner-Extranet | PX-VPN-CL01 (R81.10), PX-DMZ-GW01 | Extranet_Policy |

What shows on each page:

- **Dashboard**: 30 days of history; MDS Primary healthy, MDS Secondary standby.
- **Firewalls**: Gaia interfaces and routes on R81.20 and R82; R81.10 falls back
  to the management database, as real older gateways do. BGP peers (one up, one
  down) on BR-AUSTIN-GW01.
- **Rule Hygiene**: the four packages between them trip all nine checks.
- **Config Delta**: HQ-DC-CL01 and BR-STPAUL-GW01 have changes waiting to install.

Every address is from the documentation ranges in RFC 5737 (192.0.2.0/24,
198.51.100.0/24, 203.0.113.0/24). Ticket numbers look like `CHG-DEMO-2210`.
`tests/test_demo.py` checks the addresses, the hygiene coverage, the blocked
writes and that no socket is opened.

## Changing the data

Edit the tables near the top of `app/demo_cp.py` (`_OBJECT_LIST`,
`_PACKAGE_RULES`, `_DEVICES`). Keep names obviously fictional and addresses in
the documentation ranges, then run `uv run pytest tests/test_demo.py`.
