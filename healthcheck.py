"""Container healthcheck: GET /healthz on the local gunicorn.

Bypasses any HTTP(S)_PROXY settings (e.g. injected by Docker Desktop) and
accepts either plain HTTP (production image) or TLS with a self-signed cert
(local compose, which passes --certfile/--keyfile).
"""

import ssl
import sys
import urllib.request

_opener = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    urllib.request.HTTPSHandler(context=ssl._create_unverified_context()),
)

for scheme in ("http", "https"):
    try:
        with _opener.open(f"{scheme}://localhost:8080/healthz", timeout=4) as resp:
            if resp.status == 200:
                sys.exit(0)
    except Exception:
        continue
sys.exit(1)
