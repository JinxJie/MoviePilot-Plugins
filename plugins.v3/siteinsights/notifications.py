"""MoviePilot notification type declarations and compatibility helpers."""

from __future__ import annotations

from typing import Any

NOTIFICATION_TYPES: tuple[dict[str, Any], ...] = (
    {
        "type": "siteinsights_report",
        "name": "站点数仓·定时报告",
        "description": "日报、周报、月报发送时通知",
        "sample_title": "📊 站点数仓·日报",
        "sample_text": "📅 12-18\n📤上传 606.88TiB\n📋 今日流量 3/10站\n• 站点A\n上传：1.23GiB\n下载：456MiB",
        "variables": {
            "site_count": 10,
            "alert_count": 1,
            "period": "daily",
        },
    },
    {
        "type": "siteinsights_alert",
        "name": "站点数仓·站点异常",
        "description": "刷新或统计发现站点异常时通知",
        "sample_title": "⚠️ 站点数仓·站点异常",
        "sample_text": "共 1 站异常\n🔴 站点A · 数据过期",
        "variables": {"site_count": 1, "alert_count": 1},
    },
    {
        "type": "siteinsights_retention",
        "name": "站点数仓·保号提醒",
        "description": "站点即将到期、已超期或零流量提醒",
        "sample_title": "🛡️ 站点数仓·保号提醒",
        "sample_text": "🔴 站点A\n未保号 · 已过30天",
        "variables": {"site_count": 1, "overdue_count": 1},
    },
    {
        "type": "siteinsights_anniversary",
        "name": "站点数仓·站庆倒计时",
        "description": "站点站庆即将到来时通知",
        "sample_title": "🎂 站点数仓·站庆倒计时",
        "sample_text": "🎉 未来7天·1站站庆\n🎂站点A · 还有3天\n12-21 · 第8周年\n开站 2018-12-21",
        "variables": {"site_count": 1, "days": 7},
    },
    {
        "type": "siteinsights_signin",
        "name": "站点数仓·自动签到",
        "description": "自动签到或模拟登录结果通知",
        "sample_title": "✅ 站点数仓·自动签到",
        "sample_text": "签到 成功3 失败1\n仅登录0 待重试1\n失败：站点A",
        "variables": {"success": 3, "failed": 1, "login_only": 0, "retry": 1},
    },
    {
        "type": "siteinsights_diagnose",
        "name": "站点数仓·系统诊断",
        "description": "系统健康检查或网络连通性测试发现异常时通知",
        "sample_title": "🩺 站点数仓·系统诊断",
        "sample_text": "系统健康检查：异常\n- 下载器：连接失败\n网络连通性测试：正常",
        "variables": {"module_failed": 1, "network_failed": 0},
    },
)


def _host_supports_notice_type() -> bool:
    """Detect the v3.3.6+ post_message(notice_type=...) contract."""
    try:
        import inspect

        from app.sdk.plugin.base import _PluginBase

        signature = inspect.signature(_PluginBase.post_message)
        return "notice_type" in signature.parameters
    except Exception:  # noqa: BLE001
        return False


def notice_type_kwargs(notice_type: str) -> dict[str, Any]:
    """Pass notice_type only when the running host supports it."""
    key = str(notice_type or "").strip()
    if key and _host_supports_notice_type():
        return {"notice_type": key}
    return {}


def message_notice_kwargs(owner: Any, notice_type: str) -> dict[str, Any]:
    """Attach plugin_notice directly when constructing a Message for strict delivery."""
    key = str(notice_type or "").strip()
    if not key or not _host_supports_notice_type():
        return {}
    try:
        from app.schemas.message import PluginNoticeRef
        from app.schemas.types import ContentType

        instance_id = owner.__class__.__name__
        plugin_id = getattr(owner, "plugin_source_id", None) or instance_id
        return {
            "ctype": ContentType.PluginMessage,
            "plugin_notice": PluginNoticeRef(
                plugin_id=plugin_id,
                instance_id=instance_id,
                plugin_name=getattr(owner, "plugin_name", "") or "",
                type=key,
            ),
        }
    except Exception:  # noqa: BLE001
        return {}


def notification_types() -> list[Any]:
    """Build host PluginNotificationType objects when the SDK is available."""
    try:
        from app.sdk.notification import (
            PluginNotificationSample,
            PluginNotificationType,
        )
    except Exception:  # noqa: BLE001
        return []
    return [
        PluginNotificationType(
            type=item["type"],
            name=item["name"],
            description=item["description"],
            sample=PluginNotificationSample(
                title=item["sample_title"],
                text=item["sample_text"],
                variables=dict(item["variables"]),
            ),
        )
        for item in NOTIFICATION_TYPES
    ]
