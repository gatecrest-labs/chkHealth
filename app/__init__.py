from flask import Flask, jsonify, request, session
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

from app.config import Config
from app.security import csrf_error_response, ensure_csrf_token, validate_csrf_request

_BLUEPRINT_MODULES = [
    "app.routes.health_routes",
    "app.routes.auth_routes",
    "app.routes.admin_routes",
    "app.routes.dashboard_routes",
    "app.routes.firewall_routes",
    "app.routes.firewall_detail_routes",
    "app.routes.rule_review_routes",
    "app.routes.device_review_routes",
    "app.routes.config_delta_routes",
    "app.routes.hygiene_routes",
    "app.routes.external_api_routes",
]


def _validate_auth_config(app_config) -> None:
    import logging as _logging

    log = _logging.getLogger(__name__)
    enabled = [
        name
        for name, flag in [
            ("LDAP", app_config.get("LDAP_ENABLED")),
            ("TACACS", app_config.get("TACACS_ENABLED")),
            ("RADIUS", app_config.get("RADIUS_ENABLED")),
        ]
        if flag
    ]
    if len(enabled) > 1:
        log.warning(
            "Multiple auth providers enabled (%s); only %s will be used. "
            "Set exactly one *_ENABLED to true.",
            ", ".join(enabled),
            enabled[0],
        )
    for provider, host_key, secret_key in [
        ("LDAP", "LDAP_SERVER", "LDAP_BIND_PASSWORD"),
        ("TACACS", "TACACS_HOST", "TACACS_SECRET"),
        ("RADIUS", "RADIUS_HOST", "RADIUS_SECRET"),
    ]:
        if app_config.get(f"{provider}_ENABLED"):
            if not app_config.get(host_key):
                log.error("%s enabled but %s is not set.", provider, host_key)
            if not app_config.get(secret_key):
                log.error("%s enabled but %s is not set.", provider, secret_key)


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    _validate_auth_config(app.config)

    @app.before_request
    def _security_filters():
        if request.endpoint == "health.healthz":
            return None
        if app.config.get("DEMO_MODE"):
            from app.demo import BLOCKED_MESSAGE, blocked_write

            if blocked_write(request.method, request.path):
                return jsonify({"error": BLOCKED_MESSAGE}), 403
        ensure_csrf_token()
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if request.endpoint == "static":
                return None
            # 4tSuite's group push: bearer-token API calls with no browser session.
            if request.path.startswith("/4tsuite/"):
                return None
            if app.config.get("WTF_CSRF_ENABLED", True) and not validate_csrf_request():
                return csrf_error_response()
        return None

    @app.after_request
    def _set_security_headers(resp):
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        resp.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; "
            "font-src 'self' data:; "
            "connect-src 'self'; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "form-action 'self'; "
            "frame-ancestors 'none'"
        )
        return resp

    @app.errorhandler(RequestEntityTooLarge)
    def _file_too_large(_exc):
        if request.path.startswith("/api/") or request.path.startswith("/admin/api/"):
            return jsonify({"error": "Uploaded file is too large"}), 413
        return "Uploaded file is too large", 413

    @app.errorhandler(Exception)
    def _unhandled_exception(exc):
        if isinstance(exc, HTTPException):
            return exc
        import traceback

        app.logger.error("Unhandled exception: %s\n%s", exc, traceback.format_exc())
        if request.path.startswith("/api/") or request.path.startswith("/admin/api/"):
            return jsonify({"error": "Internal server error"}), 500
        return "Internal server error", 500

    import importlib
    from app import registry, groups as _groups

    for module_path in _BLUEPRINT_MODULES:
        mod = importlib.import_module(module_path)
        app.register_blueprint(mod.bp)

    _groups.KNOWN_TABS.update(registry.known_tabs())

    if app.config.get("DEMO_MODE"):
        from app.demo import activate as _demo_activate

        _demo_activate(_groups.KNOWN_TABS)
        app.logger.warning("DEMO MODE: synthetic Check Point data, changes disabled")

    from app.sso_verify import APP_ID, verify_service_token
    from app.tsuite_adapter import create_blueprint, session_checker_from_env

    checker = session_checker_from_env()
    app.extensions["tsuite_session_checker"] = checker  # None disables the check
    app.register_blueprint(
        create_blueprint(
            app_id=APP_ID,
            display_name="chkHealth",
            health_path="/login",
            get_tabs=lambda: sorted(registry.known_tabs()),
            get_groups=_groups.list_group_names,
            apply_group_change=_groups.apply_group_change,
            verify_service_token=verify_service_token,
            capabilities=["revocations"] if checker else [],
        )
    )

    if not app.testing:
        import threading as _t
        from datetime import datetime as _dt, timedelta as _td
        from apscheduler.schedulers.background import BackgroundScheduler
        from app.host_metrics import init_db
        from app.summary_job import run_summary_job
        from app.infra_health_cache import refresh_infra_health
        from app.domain_cache import refresh_domains
        from app.device_version_cache import refresh_device_versions

        init_db()

        scheduler = BackgroundScheduler()
        scheduler.add_job(run_summary_job, "interval", minutes=60, id="summary_job")
        scheduler.add_job(
            refresh_infra_health, "interval", minutes=15, id="infra_health"
        )
        scheduler.add_job(refresh_domains, "interval", minutes=30, id="domain_cache")
        scheduler.add_job(
            refresh_device_versions, "interval", minutes=60, id="device_versions"
        )
        from app.pending_changes_cache import refresh_pending_status

        scheduler.add_job(
            refresh_pending_status, "interval", minutes=30, id="pending_changes"
        )
        scheduler.add_job(
            refresh_pending_status,
            "date",
            run_date=_dt.now() + _td(seconds=15),
            id="pending_changes_init",
            misfire_grace_time=30,
        )
        from app.config_delta_scheduler import schedule_all_jobs as _cd_schedule

        _cd_schedule(scheduler)
        from app.rule_hygiene_scheduler import init_scheduler as _rh_init

        _rh_init(app)
        # Populate lightweight in-memory caches immediately in *this* process.
        # Each process (Flask reloader outer + inner, gunicorn workers) has its own
        # in-memory dict and must refresh independently; the debounced startup
        # sequence below only handles the expensive summary/device jobs once.
        scheduler.add_job(
            refresh_domains,
            "date",
            run_date=_dt.now() + _td(seconds=10),
            id="domain_cache_init",
            misfire_grace_time=30,
        )
        # Fire infra_health AFTER refresh_domains so it reuses the cached
        # MDS session instead of racing with a fresh login at t+5s.
        scheduler.add_job(
            refresh_infra_health,
            "date",
            run_date=_dt.now() + _td(seconds=20),
            id="infra_health_init",
            misfire_grace_time=30,
        )
        scheduler.start()

        def _startup_sequence():
            import time as _time
            from app.host_metrics import try_claim_startup
            from app.domain_cache import get_cached_domains

            if not try_claim_startup():
                return
            # Poll until domain_cache_init job populates the cache (up to 60s).
            # A fixed sleep races with slow MDS responses on startup.
            for _ in range(60):
                _time.sleep(1)
                if get_cached_domains().get("domains"):
                    break
            refresh_device_versions()  # faster (no rule counting); run first
            run_summary_job()

        _t.Thread(target=_startup_sequence, daemon=True).start()

    @app.context_processor
    def _inject_nav():
        from app.demo import DEMO_PASSWORD, DEMO_USERS

        demo = bool(app.config.get("DEMO_MODE"))
        return {
            "nav_registry": registry.get_registry(),
            "csrf_token": session.get("_csrf_token", ""),
            "demo_mode": demo,
            "demo_users": DEMO_USERS if demo else (),
            "demo_password": DEMO_PASSWORD if demo else "",
        }

    @app.route("/")
    def _root():
        from flask import redirect, url_for, session as s
        from app.routes.auth_routes import _first_allowed_url

        if "user" not in s:
            return redirect(url_for("auth.login"))
        return redirect(_first_allowed_url(s.get("allowed_tabs", [])))

    return app
