"""定时报告的周期汇总与推送日状态。"""

import re
import unicodedata
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from typing import Any

from .statistics import Point, Site, Snapshot

# 手机通知单行最多 14 个全角字符，约 28 个半角列；流量行允许略宽以避免折断箭头组。
LINE_WIDTH = 28
TRAFFIC_WIDTH = 32
MESSAGE_WIDTH = 1800
SEVERE_ALERTS = ("分享率", "上传无增长", "下降", "失败", "无有效快照")


def cell_width(text: str) -> int:
    """估算通知显示宽度：ASCII 计 1 列，中文与 emoji 计 2 列，变体选择符不占宽。"""
    return sum(
        1 if ord(ch) < 128 else 2
        for ch in text
        if unicodedata.category(ch) not in ("Mn", "Me", "Cf")
    )


def traffic(n: float | None) -> str:
    if n is None:
        return "—"
    for unit in ["B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB"]:
        if abs(n) < 1024 or unit == "EiB":
            text = f"{n:.2f}"
            if text.endswith(".00"):
                text = text[:-1]
            return f"{text} {unit}"
        n /= 1024
    raise AssertionError


def compact(n: float | None) -> str:
    """通知用紧凑流量：数字与单位之间不留空格。"""
    return traffic(n).replace(" ", "")


def wrap(
    prefix: str, items: list[str], sep: str = "、", indent: str = "   "
) -> list[str]:
    """按宽度拼接名称列表，续行缩进。"""
    lines: list[str] = []
    current = prefix
    fresh = True
    for item in items:
        candidate = f"{current}{'' if fresh else sep}{item}"
        if not fresh and cell_width(candidate) > LINE_WIDTH:
            lines.append(current)
            current = f"{indent}{item}"
        else:
            current = candidate
        fresh = False
    if current != prefix:
        lines.append(current)
    return lines


def previous(start: date, end: date) -> tuple[str, date, date]:
    last = start - timedelta(days=1)
    if start == end:
        return "昨日", last, last
    if start.day == 1 and (end + timedelta(days=1)).day == 1:
        return "上月", last.replace(day=1), last
    return "上周", last - (end - start), last


def total(values: Iterable[float | None]) -> float | None:
    known = [v for v in values if v is not None]
    return sum(known) if known else None


def points(n: float | None) -> str:
    return "—" if n is None else f"{n:,.2f}".rstrip("0").rstrip(".")


def signed(n: float | None, fmt: Callable[[float | None], str] = points) -> str:
    return ("+" if n is not None and n > 0 else "") + fmt(n)


def report_title(label: str, start: date, end: date) -> str:
    span = f"{start:%m-%d}" if start == end else f"{start:%m-%d}~{end:%m-%d}"
    return f"📊 站点{label} {span}"


def _alert_text(alert: str) -> str:
    text = alert.strip()
    text = re.sub(r"^(做种数|做种体积)下降\s*(\d+%)$", r"\1↓\2", text)
    text = re.sub(r"^连续\s*(\d+)\s*天上传无增长$", r"上传停滞\1天", text)
    return text


def alert_lines(sites: Iterable[Site]) -> list[str]:
    lines: list[str] = []
    for site in sites:
        original = [alert.strip() for alert in site.alerts if alert.strip()]
        if not original:
            continue
        alerts = [_alert_text(alert) for alert in original]
        severe = any(k in alert for alert in original for k in SEVERE_ALERTS)
        icon = "🔴" if severe else "🟡"
        head = f"{icon} {site.name} · {alerts[0]}"
        if cell_width(head) > LINE_WIDTH:
            compact_head = f"{icon} {site.name}·{alerts[0]}"
            if cell_width(compact_head) <= LINE_WIDTH:
                head = compact_head
            else:
                lines.append(f"{icon} {site.name}")
                lines.extend(f"   {alert}" for alert in alerts)
                continue
        lines.append(head)
        lines.extend(f"   {alert}" for alert in alerts[1:])
    return lines


def retention_notice(name: str, status: Any) -> list[str]:
    """生成单个站点的保号提醒行（仅未保号且达到阈值时发送）。"""
    icon = "🔴" if status.state == "overdue" else "🟡"
    line = f"{icon} {name} {status.label}"
    if cell_width(line) <= LINE_WIDTH:
        return [line]
    head, _, detail = status.label.partition(" · ")
    if detail:
        first = f"{icon} {name} {head}"
        if cell_width(first) <= LINE_WIDTH:
            return [first, f"   {detail}"]
    return [f"{icon} {name}", f"   {status.label}"]


def zero_notice(name: str, due: str) -> list[str]:
    """生成新户零流量提醒行。"""
    head = f"🌱 {name} 新户流量 0"
    detail = f"   {due[5:]} 前核实分享率流量" if due else "   新户上传、下载均为零"
    if cell_width(head) <= LINE_WIDTH:
        return [head, detail]
    return [f"🌱 {name}", "   新户流量 0", detail]


def status_lines(data: Snapshot) -> list[str]:
    sites = data.sites
    signed_count = sum(s.signed_today is True for s in sites)
    missing = [s.name for s in sites if s.signed_today is False]
    checked = [
        s for s in sites if s.checked_at[:10] == data.today and s.reachable is not None
    ]
    failed = [s.name for s in checked if not s.reachable]
    ok = len(checked) - len(failed)
    rate = f"{ok / len(checked):.1%}" if checked else "—"
    unconfirmed = len(sites) - signed_count - len(missing)
    head = f"✅ 签到 {signed_count}/{len(sites)}"
    if unconfirmed:
        head += f"|未确认 {unconfirmed}"
    lines = [head]
    if missing:
        lines.extend(wrap("⚠️ 未签到 ", missing))
    unknown = len(sites) - len(checked)
    online = f"🌐 在线 {rate}"
    if unknown:
        online += f"|未知 {unknown}"
    lines.append(online)
    if failed:
        lines.extend(wrap("🚫 访问失败 ", failed))
    return lines


def split_message(text: str, limit: int = MESSAGE_WIDTH) -> list[str]:
    """按行拆分过长通知，避免渠道截断；不截断普通长度的消息。"""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for line in text.splitlines():
        while len(line) > limit:
            if current:
                chunks.append("\n".join(current))
                current, size = [], 0
            chunks.append(line[:limit])
            line = line[limit:]
        if current and size + len(line) + 1 > limit:
            chunks.append("\n".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks or [text]


def report(data: Snapshot, start: date, end: date, limit: int) -> str:
    latest: list[Point] = []
    traffic_sites: list[tuple[str, float | None, float | None]] = []
    bonuses: list[tuple[float, str]] = []
    for site in data.sites:
        rows = [
            p for p in site.history if start.isoformat() <= p.day <= end.isoformat()
        ]
        if rows:
            latest.append(rows[-1])
        else:
            # 次日 00:00 尚未产生今日快照时，累计数据回退到截至窗口末尾的最近快照。
            older = [p for p in site.history if p.day <= end.isoformat()]
            if older:
                latest.append(max(older, key=lambda p: p.day))
        up = total(p.up for p in rows)
        down = total(p.down for p in rows)
        if (up or 0) > 0 or (down or 0) > 0:
            traffic_sites.append((site.name, up, down))
        amount = total(p.bonus_delta for p in rows)
        if amount is not None:
            bonuses.append((amount, site.name))

    traffic_sites.sort(
        key=lambda item: (
            item[1] if item[1] is not None else -1,
            item[2] if item[2] is not None else -1,
        ),
        reverse=True,
    )

    seed_value = total(p.seeding for p in latest)
    seed_text = "—" if seed_value is None else f"{points(seed_value)} 个"
    lines = [
        f"📤 累计上传 {compact(total(p.upload for p in latest))}",
        f"📥 累计下载 {compact(total(p.download for p in latest))}",
        f"🌱 做种数量 {seed_text}",
        f"📦 做种体积 {compact(total(p.size for p in latest))}",
        "",
    ]

    scope = "今日" if start == end else "本期"
    lines.append(f"📋 {scope}流量 {len(traffic_sites)}/{len(data.sites)} 站")
    for name, up, down in traffic_sites:
        detail = f"↑{compact(up)} ↓{compact(down)}"
        row = f"• {name} {detail}"
        if cell_width(row) <= TRAFFIC_WIDTH:
            lines.append(row)
        else:
            lines.append(f"• {name}")
            lines.append(f"   {detail}")

    lines.append("")
    if start != end:
        lines.append("📅 今日状态")
    lines += status_lines(data)

    if bonuses:
        lines.append("")
        bonuses.sort(key=lambda item: item[0], reverse=True)
        ranked = [(name, signed(value)) for value, name in bonuses[:limit]]
        if len(ranked) == 1:
            single = f"💎 魔力排行：{ranked[0][0]} {ranked[0][1]}"
            if cell_width(single) <= LINE_WIDTH:
                lines.append(single)
            else:
                lines.extend(["💎 魔力排行", f"1. {ranked[0][0]} {ranked[0][1]}"])
        else:
            lines.append("💎 魔力排行")
            for i, (name, value) in enumerate(ranked, 1):
                row = f"{i}. {name} {value}"
                if cell_width(row) > LINE_WIDTH:
                    lines.extend([f"{i}. {name}", f"   {value}"])
                else:
                    lines.append(row)
    return "\n".join(lines)
