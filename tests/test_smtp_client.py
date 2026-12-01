import json
import pytest
from unittest.mock import patch, MagicMock


@pytest.fixture
def smtp_config_file(tmp_path):
    cfg = {
        "host": "smtp.test.com",
        "port": 587,
        "username": "user@test.com",
        "password": "pass",
        "from_address": "chkhealth@test.com",
        "use_tls": True,
        "run_history_days": 30,
    }
    f = tmp_path / "smtp_config.json"
    f.write_text(json.dumps(cfg))
    return f


def test_load_smtp_config_reads_file(smtp_config_file):
    import app.smtp_client as mod
    cfg = mod.load_smtp_config(smtp_config_file)
    assert cfg["host"] == "smtp.test.com"
    assert cfg["port"] == 587


def test_load_smtp_config_raises_on_missing(tmp_path):
    import app.smtp_client as mod
    with pytest.raises(FileNotFoundError):
        mod.load_smtp_config(tmp_path / "nonexistent.json")


def test_send_email_calls_smtp(smtp_config_file):
    import app.smtp_client as mod
    mock_smtp = MagicMock()
    mock_smtp_class = MagicMock(return_value=mock_smtp)
    mock_smtp.__enter__ = MagicMock(return_value=mock_smtp)
    mock_smtp.__exit__ = MagicMock(return_value=False)

    with patch("smtplib.SMTP", mock_smtp_class):
        mod.send_email(
            to="ops@example.com",
            subject="Test",
            body_html="<p>Hello</p>",
            attachment_data="col1,col2\nval1,val2",
            attachment_filename="report.csv",
            attachment_mime="text/csv",
            config_path=smtp_config_file,
        )

    mock_smtp.login.assert_called_once_with("user@test.com", "pass")
    assert mock_smtp.send_message.called


def test_send_email_without_attachment(smtp_config_file):
    import app.smtp_client as mod
    mock_smtp = MagicMock()
    mock_smtp.__enter__ = MagicMock(return_value=mock_smtp)
    mock_smtp.__exit__ = MagicMock(return_value=False)

    with patch("smtplib.SMTP", MagicMock(return_value=mock_smtp)):
        mod.send_email(
            to="ops@example.com",
            subject="Test",
            body_html="<p>Hello</p>",
            config_path=smtp_config_file,
        )

    assert mock_smtp.send_message.called
