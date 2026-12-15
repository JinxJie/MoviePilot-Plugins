"""定时报告的周期汇总与推送日状态。"""

import unicodedata
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from typing import Any

from .statistics import Point, Site, Snapshot

# 手机通知单行最多 14 个全角字符，约 28 个半角列。
LINE_WIDTH = 28
SEVERE_ALERTS = ("分享率", "上传无增长", "下降", "失败", "无有效快照")
STAGE_ICONS = {"overdue": "🔴", "today": "🟠", "soon": "🟡", "pending": "❓"}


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
            return f"{n:.2f} {unit}"
        n /= 1024
    raise AssertionError


def compact(n: float | None) -> str:
    """通知用紧凑流量：数字与单位之间不留空格。"""
    return traffic(n).replace(" ", "")


def pack(parts: list[str], sep: str = "|") -> list[str]:
    """把片段拼成不超宽的行，超出时拆行。"""
    lines: list[str] = []
    current = ""
    for part in parts:
        candidate = f"{current}{sep}{part}" if current else part
        if current and cell_width(candidate) > LINE_WIDTH:
            lines.append(current)
            current = part
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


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


def alert_lines(sites: Iterable[Site]) -> list[str]:
    lines: list[str] = []
    for site in sites:
        if not site.alerts:
            continue
        severe = any(k in alert for alert in site.alerts for k in SEVERE_ALERTS)
        icon = "🔴" if severe else "🟡"
        head = f"{icon} {site.name} · {site.alerts[0]}"
        if cell_width(head) > LINE_WIDTH:
            lines.append(f"{icon} {site.name}")
            lines.extend(f"   {alert}" for alert in site.alerts)
            continue
        lines.append(head)
        lines.extend(f"   {alert}" for alert in site.alerts[1:])
    return lines


def _short_reason(reason: str) -> str:
    if "更新站点数据" in reason:
        return "请先更新站点数据"
    if "最近一次有效登录" in reason:
        return "请确认最近登录日期"
    if "登录周期" in reason:
        return "请设置登录周期"
    return reason


def retention_notice(name: str, status: Any) -> list[str]:
    """生成单个站点的保号提醒行。"""
    icon = STAGE_ICONS.get(status.state, "🟡")
    if status.state == "pending":
        lines = [f"{icon} {name} 待确认"]
        reason = _short_reason(status.reason)
        if reason:
            lines.append(f"   {reason}")
        return lines
    due = f"（{status.due[5:]}）" if status.due else ""
    line = f"{icon} {name} {status.label}{due}"
    if cell_width(line) <= LINE_WIDTH:
        return [line]
    return [f"{icon} {name}", f"   {status.label}{due}"]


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


def ratio(rows: list[Point]) -> float | None:
    valid = [
        (p.upload, p.download)
        for p in rows
        if p.upload is not None and p.download is not None
    ]
    down = sum(d for _, d in valid)
    return sum(u for u, _ in valid) / down if down else None


def report(data: Snapshot, start: date, end: date, limit: int) -> str:
    label, prior_start, prior_end = previous(start, end)
    days = (end - start).days + 1
    prior_days = (prior_end - prior_start).days + 1
    current: list[Point] = []
    latest: list[Point] = []
    baseline: list[Point] = []
    traffic_sites: list[tuple[str, float | None, float | None]] = []
    bonuses: list[tuple[float, str]] = []
    comparisons: dict[str, list[tuple[float, float]]] = {
        k: [] for k in ("up", "down", "net", "bonus_delta")
    }
    for site in data.sites:
        rows = [
            p for p in site.history if start.isoformat() <= p.day <= end.isoformat()
        ]
        prev = [
            p
            for p in site.history
            if prior_start.isoformat() <= p.day <= prior_end.isoformat()
        ]
        current.extend(rows)
        if rows:
            latest.append(rows[-1])
        if (
            prev
            and rows
            and prev[-1].day == prior_end.isoformat()
            and rows[-1].day == end.isoformat()
        ):
            baseline.append(prev[-1])
        up = total(p.up for p in rows)
        down = total(p.down for p in rows)
        if (up or 0) > 0 or (down or 0) > 0:
            traffic_sites.append((site.name, up, down))
        amount = total(p.bonus_delta for p in rows)
        if amount is not None:
            bonuses.append((amount, site.name))
        # 只比较两个完整周期都有数据的站点，避免新增站点或漏采造成虚假涨跌。
        if len(rows) != days or len(prev) != prior_days:
            continue
        for key, pairs in comparisons.items():
            values = [delta(p, key) for p in rows + prev]
            if None not in values:
                pairs.append(
                    (
                        sum(v for v in values[:days] if v is not None),
                        sum(v for v in values[days:] if v is not None),
                    )
                )

    traffic_sites.sort(
        key=lambda item: (
            item[1] if item[1] is not None else -1,
            item[2] if item[2] is not None else -1,
        ),
        reverse=True,
    )

    def change(key: str) -> tuple[str, int]:
        pairs = comparisons[key]
        if not pairs:
            return "—", 0
        now = sum(a for a, _ in pairs)
        before = sum(b for _, b in pairs)
        if before > 0 and key in ("up", "down"):
            result = f"{(now - before) / before:+.1%}"
        elif key == "bonus_delta":
            result = signed(now - before)
        else:
            result = signed(now - before, compact)
        return result, len(pairs)

    sample = max((len(pairs) for pairs in comparisons.values()), default=0)

    def annotated(key: str) -> str:
        text, count = change(key)
        return f"{text}（{count}站）" if count and count != sample else text

    def stock(key: str) -> tuple[float | None, float | None]:
        value = total(getattr(p, key) for p in latest)
        diff = None
        if (
            baseline
            and len(baseline) == len(latest)
            and all(getattr(p, key) is not None for p in latest + baseline)
        ):
            diff = sum(getattr(p, key) for p in latest) - sum(
                getattr(p, key) for p in baseline
            )
        return value, diff

    seed_value, seed_diff = stock("seeding")
    size_value, size_diff = stock("size")
    seed_text = "—" if seed_value is None else f"{points(seed_value)} 个"
    if seed_diff is not None:
        seed_text += f" ({signed(seed_diff)})"
    size_text = compact(size_value)
    if size_diff is not None:
        size_text += f" ({signed(size_diff, compact)})"
    share = ratio(latest)
    share_text = f"{share:.2f}" if share is not None else "—"

    lines = pack(
        [
            f"📤 {compact(total(p.up for p in current))}",
            f"📥 {compact(total(p.down for p in current))}",
        ]
    )
    lines += pack(
        [
            f"⚖️ {compact(total(delta(p, 'net') for p in current))}",
            f"🧩 有效 {sum(p.up is not None for p in current)}/{len(data.sites) * days}站日",
        ]
    )
    lines += pack([f"🌱 {seed_text}", f"📈 {share_text}"])
    lines.append(f"📦 {size_text}")
    lines.append(f"✨ 魔力 {signed(total(p.bonus_delta for p in current))}")

    lines.append("")
    lines.append(f"🔁 较{label}" + (f"（{sample}站）" if sample else ""))
    lines += pack([f"上传 {annotated('up')}", f"下载 {annotated('down')}"])
    lines += pack([f"净上传 {annotated('net')}", f"魔力 {annotated('bonus_delta')}"])

    lines.append("")
    scope = "今日" if start == end else "本期"
    lines.append(f"📋 {scope}流量 {len(traffic_sites)}/{len(data.sites)} 站")
    for name, up, down in traffic_sites:
        lines.append(f"• {name}")
        lines += pack([f"上传:{compact(up)}", f"下载:{compact(down)}"], sep=" ")

    lines.append("")
    lines += status_lines(data)

    if bonuses:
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


def delta(p: Point, key: str) -> float | None:
    if key == "net":
        return p.up - p.down if p.up is not None and p.down is not None else None
    value: float | None = getattr(p, key)
    return value
