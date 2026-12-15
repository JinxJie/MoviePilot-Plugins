"""定时报告的周期汇总与推送日状态。"""

from collections.abc import Callable, Iterable
from datetime import date, timedelta

from .statistics import Point, Snapshot


def traffic(n: float | None) -> str:
    if n is None:
        return "—"
    for unit in ["B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB"]:
        if abs(n) < 1024 or unit == "EiB":
            return f"{n:.2f} {unit}"
        n /= 1024
    raise AssertionError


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
    lines = [
        f"今日状态 · {data.today}",
        f"今日签到 {signed_count}/{len(sites)} 站 · 未确认 {len(sites) - signed_count - len(missing)} 站",
    ]
    if missing:
        lines.append("未签到 · " + "、".join(missing))
    lines.append(
        f"在线率 {rate}（{ok}/{len(checked)}）· 未知 {len(sites) - len(checked)} 站"
    )
    if failed:
        lines.append("访问失败 · " + "、".join(failed))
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
    uploads: list[tuple[float, str]] = []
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
        for key, ranking in [("up", uploads), ("bonus_delta", bonuses)]:
            amount = total(getattr(p, key) for p in rows)
            if amount is not None:
                ranking.append((amount, site.name))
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

    def change(key: str) -> str:
        pairs = comparisons[key]
        if not pairs:
            return "—"
        now = sum(a for a, _ in pairs)
        before = sum(b for _, b in pairs)
        if before > 0 and key in ("up", "down"):
            result = f"{(now - before) / before:+.1%}"
        else:
            result = signed(now - before, points if key == "bonus_delta" else traffic)
        return (
            result if len(pairs) == len(data.sites) else f"{result}（{len(pairs)}站）"
        )

    def stock(key: str, fmt: Callable[[float | None], str]) -> str:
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
        return f"{fmt(value)}（{signed(diff, fmt)}）"

    share = ratio(latest)
    share_text = f"{share:.2f}" if share is not None else "—"
    lines = [
        str(start) if start == end else f"{start} 至 {end}",
        f"↑ 上传  {traffic(total(p.up for p in current))}",
        f"↓ 下载  {traffic(total(p.down for p in current))}",
        f"净上传  {traffic(total(delta(p, 'net') for p in current))}",
        f"有效上传记录 {sum(p.up is not None for p in current)}/{len(data.sites) * days} 站日",
        "",
        f"做种数量  {stock('seeding', points)}",
        f"做种体积  {stock('size', traffic)}",
        f"综合分享率  {share_text}",
        f"魔力值净收益  {signed(total(p.bonus_delta for p in current))}",
        "",
        f"较{label} · 上传 {change('up')} · 下载 {change('down')}",
        f"净上传 {change('net')} · 魔力值 {change('bonus_delta')}",
        "",
        *status_lines(data),
    ]
    for title, ranking in [("上传排行", uploads), ("魔力值净收益排行", bonuses)]:
        if ranking:
            lines.extend(["", title])
            for i, (value, name) in enumerate(sorted(ranking, reverse=True)[:limit], 1):
                formatted = traffic(value) if ranking is uploads else signed(value)
                lines.append(f"{i}. {name}  {formatted}")
    return "\n".join(lines)


def delta(p: Point, key: str) -> float | None:
    if key == "net":
        return p.up - p.down if p.up is not None and p.down is not None else None
    value: float | None = getattr(p, key)
    return value
