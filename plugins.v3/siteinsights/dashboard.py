"""宿主仪表盘的原生元素块（供 iOS / 鸿蒙 App 回退渲染）。"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from .clock import plugin_now

_UNITS = ("B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB")
_TOTAL_KEYS = ("upload", "download", "seeding", "size", "bonus")


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _sum(values: list[float | None]) -> float | None:
    valid = [value for value in values if value is not None]
    return sum(valid) if valid else None


def _trim_decimal(text: str) -> str:
    if "." not in text:
        return text
    return text.rstrip("0").rstrip(".")


def fmt_bytes(value: float | None) -> str:
    """与前端 fmt 一致的二进制单位格式。"""
    if value is None or not math.isfinite(value):
        return "—"
    number = float(value)
    index = 0
    while abs(number) >= 1024 and index < len(_UNITS) - 1:
        number /= 1024
        index += 1
    if index == 0:
        return f"{number:.0f} {_UNITS[index]}"
    return f"{_trim_decimal(f'{number:.2f}')} {_UNITS[index]}"


def fmt_net(value: float | None) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    sign = "+" if value > 0 else ""
    return f"{sign}{fmt_bytes(value)}"


def fmt_ratio(value: float | None) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    return f"{value:.2f}"


def fmt_count(value: float | None) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    whole, fraction = f"{value:,.2f}".split(".")
    fraction = fraction.rstrip("0")
    return f"{whole}.{fraction}" if fraction else whole


def fmt_bonus(value: float | None) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    if abs(value) >= 1e8:
        return f"{value / 1e8:.2f} 亿"
    if abs(value) >= 1e4:
        return f"{value / 1e4:.1f} 万"
    return f"{value:,.0f}"


def _snapshot(plugin: Any, today: str) -> Any | None:
    cached = getattr(plugin, "_snapshot_cache", None)
    if not isinstance(cached, dict):
        return None
    if cached.get("generation") != getattr(plugin, "_generation", 0):
        return None
    if cached.get("today") != today:
        return None
    snapshot = cached.get("snapshot")
    return snapshot if snapshot is not None and getattr(snapshot, "sites", None) is not None else None


def _today_record(plugin: Any, today: str) -> dict[str, Any]:
    try:
        record = plugin.get_data(key=f"签到-{today}")
    except SQLAlchemyError, RuntimeError, TypeError, ValueError, AttributeError:
        return {}
    return record if isinstance(record, dict) else {}


def _signin_view(plugin: Any, sites: list[Any], today: str) -> dict[str, Any]:
    cfg = getattr(plugin, "_cfg", None)
    enabled = bool(getattr(cfg, "signin_enabled", False))
    state = getattr(plugin, "_signin_state", None)
    running = bool(getattr(state, "running", False))
    started = bool(getattr(state, "started", False))
    status_total = int(getattr(state, "total", 0) or 0)
    status_done = int(getattr(state, "done", 0) or 0)
    status_failed = int(getattr(state, "failed", 0) or 0)
    current = str(getattr(state, "current", "") or "")
    status_message = str(getattr(state, "message", "") or "")
    finished_at = str(getattr(state, "finished_at", "") or "")
    started_at = str(getattr(state, "started_at", "") or "")
    record = _today_record(plugin, today)
    results = record.get("results") if isinstance(record.get("results"), dict) else {}
    total = len(record.get("do") or []) if record else 0
    if total > 0 or running:
        if running and total == 0:
            total = status_total
            failed = status_failed
            success = max(0, status_done - failed)
            login_only = 0
            retry = 0
            pending = max(0, total - status_done)
        else:
            success = 0
            login_only = 0
            failed = 0
            for item in results.values():
                if not isinstance(item, dict):
                    continue
                if item.get("success"):
                    success += 1
                elif item.get("logged_in"):
                    login_only += 1
                else:
                    failed += 1
            retry = len(record.get("retry") or [])
            pending = max(0, total - success - login_only - failed)
        if running:
            label = "运行中"
        elif total > 0 or started:
            label = "有失败" if failed > 0 else ("已完成" if success or login_only else "待执行")
        else:
            label = "待执行"
        time_text = (finished_at or started_at)[11:16]
        if running:
            message = f"正在签到：{current}" if current else status_message or "正在执行…"
        else:
            message = status_message or (
                f"已签到 {success} 站" + (f"，失败 {failed} 站" if failed else "") if total else "今日暂无签到记录"
            )
        return {
            "source": "auto",
            "total": total,
            "success": success,
            "loginOnly": login_only,
            "failed": failed,
            "retry": retry,
            "pending": pending,
            "state": label,
            "message": message,
            "time": time_text,
        }
    total = len(sites)
    success = sum(1 for site in sites if getattr(site, "signed_today", None) is True)
    failed = sum(1 for site in sites if getattr(site, "signed_today", None) is False)
    pending = max(0, total - success - failed)
    return {
        "source": "snapshot",
        "total": total,
        "success": success,
        "loginOnly": 0,
        "failed": failed,
        "retry": 0,
        "pending": pending,
        "state": "未执行" if enabled else "未启用",
        "message": "今日自动签到尚未执行，按站点核验" if enabled else "自动签到未启用，按站点核验",
        "time": "",
    }


def _stat_cell(label: str, value: str) -> dict[str, Any]:
    return {
        "component": "VCol",
        "props": {"cols": 6, "sm": 4, "md": 4},
        "content": [
            {
                "component": "VCard",
                "props": {"variant": "tonal"},
                "content": [
                    {
                        "component": "VCardText",
                        "content": [
                            {"component": "span", "text": label},
                            {"component": "strong", "text": value},
                        ],
                    }
                ],
            }
        ],
    }


def build_elements(plugin: Any) -> list[dict[str, Any]]:
    """从缓存快照生成 iOS / 鸿蒙可原生渲染的仪表盘元素。"""
    today = plugin_now().date().isoformat()
    snapshot = _snapshot(plugin, today)
    sites = list(getattr(snapshot, "sites", None) or []) if snapshot is not None else []
    if not sites:
        return [
            {
                "component": "VAlert",
                "props": {
                    "type": "info",
                    "title": "站点数仓",
                    "text": "暂无站点快照，请打开插件工作台或等待后台刷新后查看。",
                },
            }
        ]
    latest = [site.history[-1] for site in sites if getattr(site, "history", None)]
    totals: dict[str, float | None] = {
        key: _sum([_number(getattr(point, key, None)) for point in latest]) for key in _TOTAL_KEYS
    }
    upload = totals["upload"]
    download = totals["download"]
    ratio = upload / download if upload is not None and download else None
    today_points = [
        point for site in sites for point in getattr(site, "history", []) if getattr(point, "day", "") == today
    ]
    if today_points:
        flow_label = "今日"
        flow_points = today_points
    else:
        days = sorted({str(getattr(point, "day", "")) for point in latest if getattr(point, "day", "")})
        flow_label = "各站最近更新日" if len(days) != 1 else (days[0] if days else "今日")
        flow_points = latest
    flow_up = _sum([_number(getattr(point, "up", None)) for point in flow_points])
    flow_down = _sum([_number(getattr(point, "down", None)) for point in flow_points])
    flow_net = _sum(
        [
            up - down
            for point in flow_points
            if (up := _number(getattr(point, "up", None))) is not None
            and (down := _number(getattr(point, "down", None))) is not None
        ]
    )
    start = date.fromisoformat(today) - timedelta(days=6)
    week_days = {(start + timedelta(days=offset)).isoformat() for offset in range(7)}
    week_net = _sum(
        [
            up - down
            for site in sites
            for point in getattr(site, "history", [])
            if getattr(point, "day", "") in week_days
            and (up := _number(getattr(point, "up", None))) is not None
            and (down := _number(getattr(point, "down", None))) is not None
        ]
    )
    signin = _signin_view(plugin, sites, today)
    attention = sum(1 for site in sites if getattr(site, "alerts", None))
    counts: dict[str, int] = {}
    for site in sites:
        for alert in getattr(site, "alerts", []) or []:
            counts[str(alert)] = counts.get(str(alert), 0) + 1
    top_alerts = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:3]
    elements: list[dict[str, Any]] = [
        {
            "component": "VCard",
            "props": {
                "title": "今日流量",
                "subtitle": f"{flow_label}净上传 {fmt_net(flow_net)}"
                if flow_label == "今日"
                else f"{flow_label} · 净上传 {fmt_net(flow_net)}",
            },
            "content": [
                {
                    "component": "VCardText",
                    "text": f"上传 ↑ {fmt_bytes(flow_up)} · 下载 ↓ {fmt_bytes(flow_down)}",
                },
                {
                    "component": "VCardText",
                    "text": f"近 7 天净上传 {fmt_net(week_net)}",
                },
            ],
        },
        {
            "component": "VRow",
            "content": [
                _stat_cell("累计上传", fmt_bytes(upload)),
                _stat_cell("累计下载", fmt_bytes(download)),
                _stat_cell("做种数", fmt_count(totals["seeding"])),
                _stat_cell("做种体积", fmt_bytes(totals["size"])),
                _stat_cell("魔力值", fmt_bonus(totals["bonus"])),
                _stat_cell("综合分享率", fmt_ratio(ratio)),
            ],
        },
        {
            "component": "VCard",
            "props": {
                "title": "今日签到",
                "subtitle": f"{signin['success']} / {signin['total']} 站已签到 · {signin['state']}",
            },
            "content": [
                {
                    "component": "VCardText",
                    "text": f"成功 {signin['success']} · 仅登录 {signin['loginOnly']} · 失败 {signin['failed']}",
                },
                {
                    "component": "VCardText",
                    "text": signin["message"]
                    + (f" · {signin['time']}" if signin["time"] else "")
                    + (
                        f" · 待重试 {signin['retry']}"
                        if signin["source"] == "auto" and signin["retry"] > 0 and signin["retry"] != signin["failed"]
                        else ""
                    ),
                },
            ],
        },
    ]
    if attention:
        detail = " · ".join(f"{label} {count}" for label, count in top_alerts)
        if len(counts) > len(top_alerts):
            detail += f" · 其他 {len(counts) - len(top_alerts)} 类"
        elements.append(
            {
                "component": "VAlert",
                "props": {
                    "type": "warning",
                    "title": f"需关注 {attention} 站",
                    "text": detail,
                },
            }
        )
    else:
        elements.append(
            {
                "component": "VAlert",
                "props": {"type": "success", "title": "状态良好", "text": "暂无告警"},
            }
        )
    return elements
