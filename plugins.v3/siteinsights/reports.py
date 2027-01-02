"""定时报告的周期汇总与推送日状态。"""

import re
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from typing import Any

from .statistics import REPORT_ITEM_IDS, Point, Site, Snapshot

MESSAGE_WIDTH = 1800
SEVERE_ALERTS = ("分享率", "上传无增长", "下降", "失败", "无有效快照")
# 用制表线而不是连续短横，避免被 Markdown 渲染成带大段上下间距的 <hr>。
TRAFFIC_SEPARATOR = "────────────"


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


NOTICE_WIDTH = 14


def notice_len(text: str) -> int:
    """通知行宽：BMP 字符计 1，补充平面 emoji 计 2（与浏览器字符串长度一致）。"""
    return sum(2 if ord(ch) > 0xFFFF else 1 for ch in text)


def clip(text: Any, limit: int = NOTICE_WIDTH) -> str:
    """压缩空白并截断到指定行宽，超出以省略号结尾。"""
    value = " ".join(str(text or "").split())
    if notice_len(value) <= limit:
        return value
    out = ""
    for ch in value:
        if notice_len(out + ch) > limit - 1:
            break
        out += ch
    return out + "…"


def wrap_names(
    prefix: str,
    items: Iterable[str],
    sep: str = "、",
    indent: str = "   ",
    limit: int = NOTICE_WIDTH,
) -> list[str]:
    """按字符数拼接名称列表：首行带前缀，续行缩进，每行不超过 limit。"""
    lines: list[str] = []
    current = prefix
    fresh = True
    for raw in items:
        name = clip(raw, max(1, limit - notice_len(indent)))
        candidate = f"{current}{'' if fresh else sep}{name}"
        if notice_len(candidate) > limit:
            if fresh:
                lines.append(current.rstrip())
            else:
                lines.append(current)
            current = f"{indent}{name}"
        else:
            current = candidate
        fresh = False
    if current.strip():
        lines.append(current)
    return lines


def wrap_detail(text: Any, indent: str = "   ", limit: int = NOTICE_WIDTH) -> list[str]:
    """按字符数折行长文本，每行不超过 limit。"""
    value = " ".join(str(text or "").split())
    if not value:
        return []
    width = max(1, limit - notice_len(indent))
    chunks: list[str] = []
    current = ""
    for ch in value:
        if current and notice_len(current + ch) > width:
            chunks.append(current)
            current = ch
        else:
            current += ch
    if current:
        chunks.append(current)
    return [f"{indent}{chunk}" for chunk in chunks]


def notice_traffic(n: float | None) -> str:
    """通知用紧凑流量：数字与单位不留空格，过长时减少小数位保证行宽。"""
    if n is None:
        return "—"
    value = n
    for unit in ["B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB"]:
        if abs(value) < 1024 or unit == "EiB":
            text = f"{value:.2f}"
            if text.endswith(".00"):
                text = text[:-1]
            elif len(text) + len(unit) > 9:
                text = f"{value:.1f}"
            return f"{text}{unit}"
        value /= 1024
    raise AssertionError


def notice_count(n: float | None) -> str:
    if n is None:
        return "—"
    text = f"{points(n)}个"
    if len(text) <= 7:
        return text
    return f"{n / 10000:.1f}万"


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


def _span_text(start: date, end: date) -> str:
    return f"{start:%m-%d}" if start == end else f"{start:%m-%d}~{end:%m-%d}"


def report_title(label: str, start: date, end: date) -> str:
    return f"📊 站点数仓·{label}"


def _alert_text(alert: str) -> str:
    text = alert.strip()
    text = re.sub(r"^(做种数|做种体积)下降\s*(\d+%)$", r"\1↓\2", text)
    text = re.sub(r"^连续\s*(\d+)\s*天上传无增长$", r"上传停滞\1天", text)
    return text


def fallback_alert_kind(alert: str) -> str:
    """为缺少类型码的旧数据/手工构造告警推断类型；采集类兜底。"""
    text = str(alert or "")
    if "分享率" in text:
        return "ratio"
    if "未读" in text:
        return "unread"
    if "数据过期" in text:
        return "stale"
    if "上传无增长" in text:
        return "idle"
    if "下降" in text:
        return "seed_drop"
    return "collect"


def alert_kinds_for(site: Site) -> list[str]:
    """返回与 site.alerts 对齐的告警类型码列表。"""
    kinds = list(getattr(site, "alert_kinds", None) or [])
    if len(kinds) != len(site.alerts):
        kinds = [fallback_alert_kind(alert) for alert in site.alerts]
    return kinds


def alert_lines(sites: Iterable[Site], items: Iterable[str] | None = None) -> list[str]:
    allowed = None if items is None else {str(item) for item in items}
    lines: list[str] = []
    for site in sites:
        kinds = alert_kinds_for(site)
        original = [
            alert.strip()
            for index, alert in enumerate(site.alerts)
            if alert.strip() and (allowed is None or kinds[index] in allowed)
        ]
        if not original:
            continue
        alerts = [_alert_text(alert) for alert in original]
        severe = any(k in alert for alert in original for k in SEVERE_ALERTS)
        icon = "🔴" if severe else "🟡"
        name = clip(site.name, 12)
        head = f"{icon} {name} · {alerts[0]}"
        if notice_len(head) > NOTICE_WIDTH:
            head = f"{icon} {name}·{alerts[0]}"
        if notice_len(head) <= NOTICE_WIDTH:
            lines.append(head)
            rest = alerts[1:]
        else:
            lines.append(f"{icon} {name}")
            rest = alerts
        for alert in rest:
            lines.extend(wrap_detail(alert, indent="   "))
    return lines


def retention_notice(name: str, status: Any) -> list[str]:
    """生成单个站点的保号提醒行（仅未保号且达到阈值时发送）。"""
    icon = "🔴" if status.state == "overdue" else "🟡"
    elapsed = getattr(status, "elapsed", None)
    if elapsed is not None and str(status.label).startswith("未保号"):
        detail = f"未保号 · 已过{elapsed}天"
    else:
        detail = clip(status.label, 12)
    return [f"{icon} {clip(name, 12)}", detail]


def zero_notice(name: str, due: str) -> list[str]:
    """生成新户零流量提醒行。"""
    lines = [f"🌱 {clip(name, 12)}", "新户流量 0"]
    lines.append(f"{due[5:]} 前核实" if due else "上传下载均为0")
    return lines


def signin_lines(data: Snapshot) -> list[str]:
    sites = data.sites
    signed_count = sum(s.signed_today is True for s in sites)
    missing = [s.name for s in sites if s.signed_today is False]
    unconfirmed = len(sites) - signed_count - len(missing)
    lines = [f"✅ 签到 {signed_count}/{len(sites)}"]
    if unconfirmed:
        lines.append(f"⏳ 未确认 {unconfirmed}")
    if missing:
        lines.extend(wrap_names("⚠️ 未签到 ", missing))
    return lines


def online_lines(data: Snapshot) -> list[str]:
    sites = data.sites
    checked = [
        s for s in sites if s.checked_at[:10] == data.today and s.reachable is not None
    ]
    failed = [s.name for s in checked if not s.reachable]
    ok = len(checked) - len(failed)
    rate = f"{ok / len(checked):.1%}" if checked else "—"
    lines = [f"🌐 在线 {rate}"]
    unknown = len(sites) - len(checked)
    if unknown:
        lines.append(f"❔ 未知 {unknown}")
    if failed:
        lines.extend(wrap_names("🚫 访问失败 ", failed))
    return lines


def status_lines(data: Snapshot) -> list[str]:
    return signin_lines(data) + online_lines(data)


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


def _rank_lines(ranked: list[tuple[str, str]]) -> list[str]:
    lines: list[str] = []
    for i, (name, value) in enumerate(ranked, 1):
        prefix = f"{i}. "
        row = f"{prefix}{name} {value}"
        if notice_len(row) <= NOTICE_WIDTH:
            lines.append(row)
        else:
            lines.append(f"{prefix}{clip(name, NOTICE_WIDTH - notice_len(prefix))}")
            lines.append(f"   {clip(value, NOTICE_WIDTH - 3)}")
    return lines


def report(
    data: Snapshot,
    start: date,
    end: date,
    limit: int,
    items: Iterable[str] | None = None,
) -> str:
    selected = (
        set(REPORT_ITEM_IDS)
        if items is None
        else {item for item in items if item in REPORT_ITEM_IDS}
    )
    if not selected:
        return ""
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

    sections: list[str] = []
    overview = [f"📅 {_span_text(start, end)}"]
    if "summary" in selected:
        overview.extend(
            [
                f"📤上传 {notice_traffic(total(p.upload for p in latest))}",
                f"📥下载 {notice_traffic(total(p.download for p in latest))}",
                f"🌱做种 {notice_count(total(p.seeding for p in latest))}",
                f"📦体积 {notice_traffic(total(p.size for p in latest))}",
            ]
        )
    sections.append("\n".join(overview))

    if "traffic" in selected:
        scope = "今日" if start == end else "本期"
        traffic_lines = [f"📋 {scope}流量 {len(traffic_sites)}/{len(data.sites)}站"]
        for index, (name, up, down) in enumerate(traffic_sites):
            if index:
                traffic_lines.append(TRAFFIC_SEPARATOR)
            traffic_lines.append(f"• {clip(name, 12)}")
            traffic_lines.append(f"上传：{notice_traffic(up)}")
            traffic_lines.append(f"下载：{notice_traffic(down)}")
        sections.append("\n".join(traffic_lines))

    status: list[str] = []
    if "signin" in selected:
        status += signin_lines(data)
    if "online" in selected:
        status += online_lines(data)
    if status:
        if start != end:
            status.insert(0, "📅 今日状态")
        sections.append("\n".join(status))

    if "bonus" in selected and bonuses:
        bonuses.sort(key=lambda item: item[0], reverse=True)
        ranked = [(name, signed(value)) for value, name in bonuses[:limit]]
        single = (
            f"💎 魔力排行：{ranked[0][0]} {ranked[0][1]}" if len(ranked) == 1 else ""
        )
        if single and notice_len(single) <= NOTICE_WIDTH:
            sections.append(single)
        else:
            sections.append("\n".join(["💎 魔力排行", *_rank_lines(ranked)]))
    return "\n\n".join(sections)
