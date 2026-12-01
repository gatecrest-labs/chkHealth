from unittest.mock import patch, MagicMock


def test_get_cached_gateways_returns_empty_on_cold_start():
    import importlib
    import app.pending_changes_cache as mod
    importlib.reload(mod)
    result = mod.get_cached_gateways("CORP")
    assert result["status"] == "empty"
    assert result["gateways"] == []


def test_refresh_pending_status_populates_cache(app_ctx):
    import app.pending_changes_cache as mod
    fake_gw = [{"name": "GW-01", "ip": "10.0.0.1", "policy_package": "P", "install_status": "insync"}]

    mock_client = MagicMock()
    mock_client.get_gateways_with_status.return_value = fake_gw
    mock_ctx = MagicMock()
    mock_ctx.__enter__ = MagicMock(return_value=mock_client)
    mock_ctx.__exit__ = MagicMock(return_value=False)

    with patch("app.pending_changes_cache.get_cached_domains",
               return_value={"domains": [{"name": "CORP"}]}):
        with patch("app.pending_changes_cache.make_client", return_value=mock_ctx):
            mod.refresh_pending_status()

    result = mod.get_cached_gateways("CORP")
    assert result["status"] == "ok"
    assert result["gateways"] == fake_gw


def test_get_cached_gateways_unknown_domain_returns_empty(app_ctx):
    import app.pending_changes_cache as mod
    result = mod.get_cached_gateways("NONEXISTENT")
    assert result["status"] == "empty"
    assert result["gateways"] == []
