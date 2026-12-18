"""Turning exceptions into messages that are safe to send to the browser.

Two kinds of failure reach a route's ``except`` clause:

* **Expected errors** the app raises on purpose with a message written for the
  person using it, such as a validator's ``ValueError("email is required")`` or
  a ``KeyError("Job ... not found")``. Show the message with
  :func:`public_message`: it returns the message text only, never the
  exception's type, repr or traceback (and no stray quotes around a
  ``KeyError``'s text).
* **Unexpected failures** (a library, the network, the disk, the management
  server) whose text can carry file paths, hostnames or upstream responses. Log
  them in full with :func:`internal_error` and show a fixed message instead.

Never put ``str(exc)``, ``repr(exc)`` or a traceback in a response. For a whole
JSON error response, :func:`app.security.internal_api_error` and
:func:`app.security.upstream_api_error` do the same job.
"""

from __future__ import annotations

import uuid

from app.app_logger import app_log

DEFAULT_PUBLIC = "The request could not be completed."


def public_message(exc: BaseException, fallback: str = DEFAULT_PUBLIC) -> str:
    """The message an expected, app-raised error was written with."""
    msg = exc.args[0] if exc.args else ""
    if isinstance(msg, str) and msg.strip():
        return msg
    return fallback


def internal_error(component: str, message: str, exc: BaseException, **extra) -> str:
    """Log an unexpected failure in full; return ``message`` for the browser.

    ``message`` is a fixed sentence such as "Could not read the rulebase"; the
    returned text adds an error id that matches the server log entry.
    """
    eid = uuid.uuid4().hex[:12]
    app_log(
        "ERROR",
        component,
        message,
        error_id=eid,
        exc_type=type(exc).__name__,
        exc=str(exc),
        **extra,
    )
    return f"{message}. Details are in the server log (error id {eid})."
