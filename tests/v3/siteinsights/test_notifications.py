import sys
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import app.plugins.siteinsights as plugin
from app.plugins.siteinsights import SiteInsights, notifications, redaction
from app.plugins.siteinsights.reports import notice_len
from app.plugins.siteinsights.signin.runner import _site_result
from app.plugins.siteinsights.statistics import Site, Snapshot


def test_notification_types_are_declared_and_convertible(monkeypatch):
    types = notifications.NOTIFICATION_TYPES
    assert [item["type"] for item in types] == [
        "siteinsights_report",
        "siteinsights_alert",
        "siteinsights_retention",
        "siteinsights_anniversary",
        "siteinsights_signin",
        "siteinsights_diagnose",
    ]
    assert all(item["sample_title"] and item["sample_text"] for item in types)
    for item in types:
        for line in [item["sample_title"], *item["sample_text"].splitlines()]:
            assert notice_len(line) <= 14, (item["type"], line)
    assert SiteInsights.get_notification_types() == []

    class FakeType:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class FakeSample:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    monkeypatch.setitem(
        sys.modules,
        "app.sdk.notification",
        SimpleNamespace(
            PluginNotificationType=FakeType, PluginNotificationSample=FakeSample
        ),
    )
    built = notifications.notification_types()
    assert len(built) == 6
    assert built[0].kwargs["type"] == "siteinsights_report"
    assert built[3].kwargs["type"] == "siteinsights_anniversary"
    assert built[4].kwargs["sample"].kwargs["variables"]["failed"] == 1
    assert built[5].kwargs["type"] == "siteinsights_diagnose"


def test_notice_type_kwargs_respects_host_capability(monkeypatch):
    monkeypatch.setattr(notifications, "_host_supports_notice_type", lambda: False)
    assert notifications.notice_type_kwargs("siteinsights_report") == {}
    monkeypatch.setattr(notifications, "_host_supports_notice_type", lambda: True)
    assert notifications.notice_type_kwargs("siteinsights_report") == {
        "notice_type": "siteinsights_report"
    }
    assert notifications.notice_type_kwargs("") == {}


def test_redaction_masks_credentials_and_keeps_normal_text():
    raw = (
        "Cookie: sid=abc; uid=1\n"
        "Authorization: Bearer eyJabcdefgh.abcdefgh.abcdefgh\n"
        "token=secret123 api_key: xyz\n"
        "https://user:pass@example.com/path?token=qq&x=1\n"
        "Cookie已失效，签到失败"
    )
    cleaned = redaction.redact_sensitive_text(raw)
    for secret in ("sid=abc", "secret123", "xyz", "user:pass", "qq", "eyJabcdefgh"):
        assert secret not in cleaned
    assert "Cookie已失效，签到失败" in cleaned


def test_deliver_notice_redacts_text_and_uses_notice_type(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({"enabled": True})
    send = Mock()
    monkeypatch.setattr(instance, "chain", None, raising=False)
    monkeypatch.setattr(instance, "post_message", send)
    monkeypatch.setattr(plugin, "notice_type_kwargs", lambda key: {"notice_type": key})
    instance._deliver_notice(
        "保号提醒 token=title-secret",
        "Cookie: sid=body-secret",
        "event-1",
    )
    kwargs = send.call_args.kwargs
    assert "title-secret" not in kwargs["title"]
    assert "body-secret" not in kwargs["text"]
    assert kwargs["notice_type"] == "siteinsights_retention"


def test_digest_redacts_and_marks_report_and_alert(monkeypatch):
    instance = SiteInsights()
    instance.init_plugin({"enabled": True, "daily": True, "warn": True})
    now = datetime.fromisoformat("2024-04-01T06:00:00+08:00")
    monkeypatch.setattr(plugin, "plugin_now", lambda: now)
    data = Snapshot(
        today="2024-04-01",
        sites=[Site(id="1", name="A", alerts=["Cookie: sid=alert-secret"])],
    )
    monkeypatch.setattr(plugin, "collect", Mock(return_value=data))
    monkeypatch.setattr(plugin, "report", lambda *_args: "日报 token=report-secret")
    monkeypatch.setattr(plugin, "split_message", lambda text: [text])
    monkeypatch.setattr(instance, "_supplement_signins", Mock())
    monkeypatch.setattr(plugin, "notice_type_kwargs", lambda key: {"notice_type": key})
    send = Mock()
    monkeypatch.setattr(instance, "post_message", send)
    instance._digest(instance._generation)
    by_type = {call.kwargs["notice_type"]: call.kwargs for call in send.call_args_list}
    assert set(by_type) == {"siteinsights_report", "siteinsights_alert"}
    assert "report-secret" not in by_type["siteinsights_report"]["text"]
    assert "alert-secret" not in by_type["siteinsights_alert"]["text"]


def test_site_result_redacts_secret_message():
    result = _site_result("A", False, "Cookie: sid=secret", "签到")
    assert "secret" not in result.message
