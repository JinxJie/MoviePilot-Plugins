"""站点监护数据：从 savept.icu 抓取站点存活状态、开站与站庆信息。"""

from __future__ import annotations

import re
from contextlib import closing
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Literal
from urllib.parse import urljoin, urlsplit

from app.sdk.logging import logger
from app.sdk.network import RequestUtils
from lxml import etree
from pydantic import BaseModel, Field

from .clock import plugin_now
from .proxy import proxy_for

DEFAULT_SOURCE_URL = "https://savept.icu/"
MONITOR_CACHE_KEY = "monitor-snapshot"
MONITOR_FETCH_TIMEOUT = 15
MONITOR_MAX_HTML_BYTES = 4 * 1024 * 1024
# 非手动触发（后台/页面触发）的最小重试间隔，避免数据源不可用时反复请求。
MONITOR_RETRY_SECONDS = 600
MONITOR_DEFAULT_INTERVAL_HOURS = 12

MonitorStatus = Literal["healthy", "critical", "closed", "unknown"]


class MonitorError(RuntimeError):
    """监护数据抓取或解析失败，消息可直接展示给用户。"""


class MonitorSite(BaseModel):
    name: str = ""
    domain: str = ""
    aliases: list[str] = Field(default_factory=list)
    status: MonitorStatus = "unknown"
    status_text: str = ""
    site_type: str = ""
    year: str = ""
    open_time: str = ""
    close_time: str = ""
    duration_text: str = ""
    anniversary_text: str = ""


class MonitorSnapshot(BaseModel):
    source_url: str = DEFAULT_SOURCE_URL
    fetched_at: str = ""
    warning: str = ""
    sites: list[MonitorSite] = Field(default_factory=list)


class MonitorMeta(BaseModel):
    enabled: bool = True
    source_url: str = ""
    fetched_at: str = ""
    total: int = 0
    matched: int = 0
    warning: str = ""


class MonitorRefresh(BaseModel):
    saved: bool = False
    message: str = ""
    meta: MonitorMeta | None = None


def normalize_host(value: Any) -> str:
    """规范化主机名：小写、去端口、去前导 www.。"""
    raw = str(value or "").strip().lower()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        host = (urlsplit(raw).hostname or "").strip(".")
    except ValueError:
        return ""
    return host.removeprefix("www.")


def host_from_url(url: Any) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        return normalize_host(urlsplit(raw).hostname or "")
    except ValueError:
        return ""


def normalize_source_url(value: Any) -> str:
    raw = str(value or "").strip() or DEFAULT_SOURCE_URL
    if not raw.lower().startswith(("http://", "https://")):
        return DEFAULT_SOURCE_URL
    return raw


def _has_class(name: str) -> str:
    return f'contains(concat(" ", normalize-space(@class), " "), " {name} ")'


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _date_text(value: Any) -> str:
    text = _clean(value)
    return "" if text in {"", "未知", "-", "--", "无"} else text


def _first(nodes: list[Any]) -> Any:
    return nodes[0] if nodes else None


def normalize_status(status_key: Any, status_text: Any) -> MonitorStatus:
    key = _clean(status_key).lower()
    text = _clean(status_text)
    if key == "online" or "运行" in text or "健康" in text:
        return "healthy"
    if (
        key in {"down", "critical"}
        or "故障" in text
        or "病危" in text
        or "抢救" in text
    ):
        return "critical"
    if key in {"closed", "offline"} or "关站" in text or "死亡" in text:
        return "closed"
    return "unknown"


def parse_html(html: str, source_url: str, fetched_at: str) -> MonitorSnapshot:
    """解析 savept.icu 页面中的站点卡片。"""
    root = etree.HTML(html)
    if root is None:
        raise MonitorError("监护页面无法解析")
    sites: list[MonitorSite] = []
    anchors = root.xpath(f"//a[{_has_class('card-link')}][@href]")
    for anchor in anchors:
        card = _first(anchor.xpath(f".//div[{_has_class('card')}]"))
        if card is None:
            continue
        title_node = _first(card.xpath(f".//*[{_has_class('card-title')}]"))
        name = _clean("".join(title_node.itertext())) if title_node is not None else ""
        href = _clean(anchor.get("href"))
        url = urljoin(source_url, href) if href else ""
        aliases: list[str] = []
        for candidate in (
            host_from_url(url),
            normalize_host(anchor.get("data-domain")),
        ):
            if candidate and candidate not in aliases:
                aliases.append(candidate)
        if not name and not aliases:
            continue
        status_node = _first(card.xpath(f".//*[{_has_class('status-strip')}]"))
        status_text = (
            _clean(status_node.get("title")) if status_node is not None else ""
        )
        anniv_node = _first(card.xpath(f".//*[{_has_class('anniversary-badge')}]"))
        duration_node = _first(card.xpath(f".//*[{_has_class('duration-badge')}]"))
        raw_type = _clean(anchor.get("data-type"))
        site_type = "内站" if raw_type == "internal" else ("外站" if raw_type else "")
        sites.append(
            MonitorSite(
                name=name,
                domain=aliases[0] if aliases else "",
                aliases=aliases,
                status=normalize_status(anchor.get("data-status"), status_text),
                status_text=status_text,
                site_type=site_type,
                year=_clean(anchor.get("data-year")),
                open_time=_date_text(card.get("data-opentime")),
                close_time=_date_text(card.get("data-closetime")),
                duration_text=(
                    _clean("".join(duration_node.itertext()))
                    if duration_node is not None
                    else ""
                ),
                anniversary_text=(
                    _clean("".join(anniv_node.itertext()))
                    if anniv_node is not None
                    else ""
                ),
            )
        )
    if not sites:
        raise MonitorError("未解析到站点监护数据，页面结构可能已变化")
    return MonitorSnapshot(source_url=source_url, fetched_at=fetched_at, sites=sites)


def fetch_snapshot(
    url: str, use_proxy: bool = False, now: datetime | None = None
) -> MonitorSnapshot:
    """抓取并解析监护页面；失败时抛出 MonitorError。"""
    source = normalize_source_url(url)
    proxies = proxy_for(SimpleNamespace(proxy=False), use_proxy)
    try:
        with closing(
            RequestUtils(proxies=proxies, timeout=MONITOR_FETCH_TIMEOUT, verify=True)
        ) as client:
            response = client.get_res(url=source, allow_redirects=True)
            status = getattr(response, "status_code", None)
            if response is None or status != 200:
                raise MonitorError(f"监护页面请求失败（HTTP {status or '无响应'}）")
            html = RequestUtils.get_decoded_html_content(response)
    except MonitorError:
        raise
    except Exception as error:
        logger.warning(f"站点数仓：监护页面请求异常：{type(error).__name__}")
        raise MonitorError("监护页面请求异常") from error
    if not isinstance(html, str) or not html.strip():
        raise MonitorError("监护页面内容为空")
    if len(html) > MONITOR_MAX_HTML_BYTES:
        raise MonitorError("监护页面过大，已跳过解析")
    stamp = (now or plugin_now()).strftime("%Y-%m-%d %H:%M:%S")
    return parse_html(html, source, stamp)


def snapshot_due(
    snapshot: MonitorSnapshot | None, interval_hours: int, now: datetime
) -> bool:
    """缓存缺失或距上次抓取达到间隔时返回 True。"""
    if snapshot is None or not snapshot.fetched_at:
        return True
    try:
        fetched = datetime.strptime(snapshot.fetched_at, "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=now.tzinfo
        )
    except (TypeError, ValueError):
        return True
    hours = max(1, int(interval_hours or MONITOR_DEFAULT_INTERVAL_HOURS))
    age = (now - fetched).total_seconds()
    return age < 0 or age >= hours * 3600


def build_index(sites: list[MonitorSite]) -> dict[str, MonitorSite]:
    """按主机名建立索引（含别名）。"""
    index: dict[str, MonitorSite] = {}
    for site in sites:
        for host in [site.domain, *site.aliases]:
            key = normalize_host(host)
            if key:
                index.setdefault(key, site)
    return index


def _name_keys(value: Any) -> set[str]:
    text = _clean(value).lower()
    if not text:
        return set()
    keys = {re.sub(r"[\s\-_·|/()（）\[\]【】]+", "", text)}
    for separator in (" - ", " – ", " — ", " | ", "｜", "/"):
        if separator in text:
            for part in text.split(separator):
                part = part.strip()
                if part:
                    keys.add(re.sub(r"[\s\-_·|/()（）\[\]【】]+", "", part))
    return {key for key in keys if key}


_SECOND_LEVEL_LABELS = {"co", "com", "net", "org", "gov", "edu", "ac"}


def _core_label(host: Any) -> str:
    """取主域名的核心标签（去子域与公共后缀），如 pt.agsvpt.cn → agsvpt。"""
    labels = [part for part in normalize_host(host).split(".") if part]
    if len(labels) < 2:
        return ""
    labels = labels[:-1]
    if len(labels) > 1 and labels[-1] in _SECOND_LEVEL_LABELS:
        labels = labels[:-1]
    core = labels[-1] if labels else ""
    return core if len(core) >= 4 else ""


def match_site(
    host: str, name: str, index: dict[str, MonitorSite], by_name: dict[str, MonitorSite]
) -> MonitorSite | None:
    """按域名（精确/后缀/主域标签）优先、名称兜底匹配站点。"""
    key = normalize_host(host)
    if key:
        direct = index.get(key)
        if direct is not None:
            return direct
        # 后缀匹配（pt.example.org ↔ example.org），取最长匹配。
        best: tuple[int, MonitorSite] | None = None
        for candidate, record in index.items():
            if "." not in candidate:
                continue
            if (key.endswith("." + candidate) or candidate.endswith("." + key)) and (
                best is None or len(candidate) > best[0]
            ):
                best = (len(candidate), record)
        if best is not None:
            return best[1]
        # 主域标签匹配（agsvpt.com ↔ pt.agsvpt.cn）：域名主体一致但子域或后缀不同。
        label = _core_label(key)
        if label:
            for candidate, record in index.items():
                if _core_label(candidate) == label:
                    return record
    for alias in _name_keys(name):
        record = by_name.get(alias)
        if record is not None:
            return record
    return None


def build_name_index(sites: list[MonitorSite]) -> dict[str, MonitorSite]:
    index: dict[str, MonitorSite] = {}
    for site in sites:
        for key in _name_keys(site.name):
            index.setdefault(key, site)
    return index


def save_snapshot(plugin: Any, snapshot: MonitorSnapshot) -> None:
    plugin.save_data(key=MONITOR_CACHE_KEY, value=snapshot.model_dump())


def load_snapshot(plugin: Any) -> MonitorSnapshot | None:
    try:
        raw = plugin.get_data(key=MONITOR_CACHE_KEY)
    except Exception:  # noqa: BLE001 - 缓存损坏或数据库异常时按无缓存处理
        return None
    if not isinstance(raw, dict):
        return None
    try:
        snapshot = MonitorSnapshot.model_validate(raw)
    except Exception:  # noqa: BLE001
        return None
    return snapshot if snapshot.sites else None
