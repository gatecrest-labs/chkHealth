<picture>
  <source media="(prefers-color-scheme: dark)" srcset="logo-dark.svg">
  <img alt="chkHealth logo" src="logo.svg" width="240">
</picture>

# chkHealth — Check Point Operations Dashboard

A read-only web dashboard for **Check Point Provider-1 (MDS)** environments.

## Features

- **Dashboard** — managed gateway counts, 30-day trend charts, infrastructure health (MDS HA pair + log servers)
- **Firewalls** — browse gateways and clusters by domain with full details
- **Rule Review** — view access rulebases, look up objects, interfaces, and NAT rules by domain
- **Device Review** — cross-domain gateway/cluster version distribution with per-domain device details and software blade status
- **Rule Hygiene** — nine checks on a policy package (unnamed, unlogged, shadowed, disabled, time-limited, un-hit, redundant, over-permissive, broken references), with scheduled email exports
- **Config Delta** — which gateways have changes waiting to be installed, and what changed, by domain, with scheduled email reports
- **Admin** — local user management, group-based access control, application logs
- **Demo mode** — the whole app on a synthetic Provider-1, no Check Point server needed
- **4tExecutive feed** — a token-protected fleet summary (gateway SIC trust, pending installs, versions, rules, management health) for the 4tExecutive board
- **Claude plugin** — read-only Check Point tools and skills for Claude Code: gateway health, hygiene reviews, pending installs and where-used

## Try it with demo data

Demo mode runs every page on a built-in, fictional Check Point environment:
three domains, ten gateways and clusters across R81.10, R81.20 and R82, a
standby MDS, a cluster member that has lost SIC, and policies seeded to trip
every Rule Hygiene check. It needs no management server, API key, `.env` file
or directory service, and it never opens a connection to a real host.

```bash
docker compose -f docker-compose.demo.yml up --build
# open http://127.0.0.1:8200
```

Or without Docker:

```bash
uv sync
DEMO_MODE=true uv run flask --app wsgi run --port 8200
```

Sign in as `demo-admin` (sees everything) or `demo-analyst` (a viewer limited
to two domains), password `gatecrest-demo`. Admin changes are refused, email is
never sent, and the data is thrown away when the container stops. All addresses
are from the documentation ranges (192.0.2.0/24, 198.51.100.0/24,
203.0.113.0/24) and all host names end in `.demo.invalid`. Never set
`DEMO_MODE` on a production instance: it replaces your Check Point settings and
sign-ins. See [docs/demo.md](docs/demo.md) for what the demo contains.

## Use it from Claude

chkHealth is also a Claude Code plugin. Claude gets read-only tools for
gateway and cluster health, rule hygiene, changes waiting for install and
object where-used, plus skills that turn them into a ranked answer. It can't
change policy, objects or gateways: every API call is checked against a
read-only list before it is sent. Demo mode is on until you give it an MDS and
a read-only API key.

```text
/plugin marketplace add gatecrest-labs/chkhealth
/plugin install chkhealth@gatecrest-labs-chkhealth
```

Then ask, for example, "How are the firewalls in HQ-Datacenter looking?" See
[docs/claude-plugin.md](docs/claude-plugin.md).

## Screenshots

### Dashboard
Summary counts, 30-day trend charts, and live infrastructure health for MDS servers and log servers.

![Dashboard](docs/screenshots/dashboard.png)

### Firewalls
Browse all gateways and clusters by domain with version, management IP, SIC status, and comments.

![Firewalls](docs/screenshots/firewalls.png)

### Rule Review
Load and search access rulebases by domain and policy package.

![Rule Review](docs/screenshots/rule_review.png)

### Device Review
Cross-domain version distribution and per-domain device details with active software blades.

![Device Review](docs/screenshots/device_review.png)

## Requirements

- Python ≥ 3.11
- [UV](https://docs.astral.sh/uv/) package manager
- A Check Point Provider-1 (MDS) environment with a read-only API key (not needed for [demo mode](#try-it-with-demo-data))

---

## Deployment

### macOS (local development)

```bash
# Install UV if not already installed
curl -LsSf https://astral.sh/uv/install.sh | sh

git clone https://github.com/gatecrest-labs/chkHealth.git
cd chkHealth
uv sync

cp .env.example .env
# Edit .env — set SECRET_KEY, CP_MDS_PRIMARY, CP_API_KEY, etc.
# Generate a SECRET_KEY: python manage_users.py secret

python manage_users.py add admin --role admin
uv run flask --app app run --debug
```

Open http://127.0.0.1:5000

#### HTTPS with a self-signed cert (Mac only — quick local testing)

If you need HTTPS to test across your network or want secure cookies enabled, generate a self-signed cert:

```bash
bash scripts/gen-cert.sh
```

The script detects your Mac's LAN IP and bakes it into the cert's SAN so browsers don't flag an address mismatch. Then run with:

```bash
uv run flask run --host=0.0.0.0 --port=5000 --cert=certs/cert.pem --key=certs/key.pem
```

Also set `COOKIE_SECURE=true` in your `.env`.

To avoid the browser security warning on your own machine, trust the cert in your Mac Keychain (one-time):

```bash
sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain certs/cert.pem
```

Other devices on the network will see an untrusted-cert warning the first time — click through once to proceed. The cert is valid for 397 days; re-run `gen-cert.sh` to rotate it.

> **Note:** `certs/` is gitignored. For Linux, containers, or production, terminate TLS at a reverse proxy (nginx, Caddy) rather than in Flask/gunicorn.

### Red Hat Enterprise Linux / Rocky Linux / AlmaLinux

```bash
# Install Python 3.11+ (RHEL 9 ships with 3.11; RHEL 8 needs the module stream)
# RHEL 9:
sudo dnf install -y python3.11 python3.11-pip

# Install UV
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.bashrc   # or open a new shell

# Clone and set up the project
git clone https://github.com/gatecrest-labs/chkHealth.git
cd chkHealth
uv sync --extra prod

cp .env.example .env
# Edit .env — fill in all CP_* values and SECRET_KEY

python manage_users.py add admin --role admin

# Run under gunicorn for production use
uv run gunicorn --workers 2 --bind 0.0.0.0:8080 wsgi:application
```

To run as a systemd service, create `/etc/systemd/system/chkhealth.service`:

```ini
[Unit]
Description=chkHealth web application
After=network.target

[Service]
Type=simple
User=appuser
WorkingDirectory=/opt/chkhealth
EnvironmentFile=/opt/chkhealth/.env
ExecStart=/opt/chkhealth/.venv/bin/gunicorn --workers 2 --bind 127.0.0.1:8080 wsgi:application
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now chkhealth
```

### Container (Docker / Podman)

Create a `Dockerfile` at the project root:

```dockerfile
FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml .
RUN pip install uv && uv sync --no-dev --extra prod

COPY app/ app/
COPY wsgi.py manage_users.py ./

# Runtime data lives in a mounted volume — not baked into the image
VOLUME ["/app/data"]
ENV USERS_FILE=/app/data/users.json
ENV GROUPS_FILE=/app/data/groups.json
ENV APP_SETTINGS_FILE=/app/data/app_settings.json
ENV METRICS_DB_PATH=/app/data/metrics.db

EXPOSE 8080
CMD ["uv", "run", "gunicorn", "--workers", "2", "--bind", "0.0.0.0:8080", "wsgi:application"]
```

```bash
# Build
docker build -t chkhealth .

# Run (pass .env file; mount a data volume for persistent users/groups)
docker run -d \
  --name chkhealth \
  --env-file .env \
  -v chkhealth-data:/app/data \
  -p 8080:8080 \
  chkhealth
```

> **Note:** The container image never contains `.env`, `users.json`, `groups.json`, or any credentials. Always pass secrets via `--env-file` or orchestrator secrets (Kubernetes Secrets, Podman secrets, etc.).

---

### Deploy to Kubernetes (Helm)

[`charts/chkhealth/`](charts/chkhealth/) deploys chkHealth to GKE, or any Kubernetes cluster, in one command:

```bash
helm install chkhealth charts/chkhealth --namespace chkhealth --create-namespace \
  --set image.repository=<registry>/chkhealth --set image.tag=<tag> \
  --set env.CP_MDS_PRIMARY=<management server>
```

Add `-f charts/chkhealth/values-demo.yaml` to try it in demo mode (leave out `env.CP_MDS_PRIMARY`).

It creates the same objects as the GKE Terraform in
[gatecrest-labs/terraform-scripts](https://github.com/gatecrest-labs/terraform-scripts), so deploy
with one or the other. Secrets stay out of the chart: you create a Kubernetes Secret and Helm's
notes print the command. The chart's [README](charts/chkhealth/README.md) lists the settings.

## Configuration

See `.env.example` for all available configuration options.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## Security

See [SECURITY.md](SECURITY.md) for how to report vulnerabilities.

## License

[MIT](LICENSE)
