"""Read-only external API for 4tExecutive.

  GET /external/api/executive/summary   Fleet summary for the executive board

Authentication: ``Authorization: Bearer <token>``, where the token is the
``EXECUTIVE_API_TOKEN`` setting. With no token set (or one shorter than 32
characters) the endpoint answers 503 and nothing is served. No browser
session is involved, and the route only reads in-memory caches.
"""

from __future__ import annotations

import hashlib
import hmac

from flask import Blueprint, current_app, jsonify, request

from app.app_logger import app_log
from app.security import internal_api_error

bp = Blueprint("external_api", __name__, url_prefix="/external/api")

MIN_TOKEN_LENGTH = 32


def _configured_token() -> str:
    token = (current_app.config.get("EXECUTIVE_API_TOKEN") or "").strip()
    return token if len(token) >= MIN_TOKEN_LENGTH else ""


def _token_matches(expected: str) -> bool:
    auth = request.headers.get("Authorization", "")
    if not auth.lower().startswith("bearer "):
        return False
    provided = auth[7:].strip()
    # Compare digests so the comparison takes the same time whatever the length.
    return hmac.compare_digest(
        hashlib.sha256(provided.encode()).digest(),
        hashlib.sha256(expected.encode()).digest(),
    )


def _gate():
    expected = _configured_token()
    if not expected:
        return jsonify({"error": "External API is disabled"}), 503
    if not _token_matches(expected):
        app_log(
            "WARN",
            "external_api",
            f"Unauthorized request to {request.path}",
            remote=request.remote_addr,
        )
        return jsonify({"error": "Unauthorized: valid Bearer token required"}), 401
    return None


@bp.route("/executive/summary")
def executive_summary():
    err = _gate()
    if err:
        return err
    try:
        from app.executive_summary import build_payload

        resp = jsonify(build_payload())
    except Exception as exc:
        return internal_api_error("external_api", exc)
    resp.headers["Cache-Control"] = "no-store"
    return resp
