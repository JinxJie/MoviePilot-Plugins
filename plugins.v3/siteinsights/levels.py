"""读取站点等级规则与个人中心做种积分，供等级弹窗展示。"""

import copy
import re
from contextlib import ExitStack, closing
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from app.sdk.config import settings
from app.sdk.network import RequestUtils
from lxml import etree
from pydantic import BaseModel

from . import official
from .clock import plugin_now
from .retention_profile import (
    _candidate_urls,
    _clean_root,
    _identity_matches,
    _looks_logged_in,
    _redirects_to_login,
    _text,
)
from .statistics import homepage

_READ_EXCEPTIONS = (OSError, ValueError, TypeError, RuntimeError, etree.LxmlError)
CACHE_VERSION = 2
CACHE_DAYS = 7
FAIL_CACHE_DAYS = 1
_MAX_PRIVILEGES = 12

_TRAD_LEVEL = str.maketrans(
    "週載傳積種達於過時間註冊級從無為須連續會僅錄陸號帳戶刪長瀏覽凍結",
    "周载传积种达于过时间注册级从无为须连续会仅录陆号账户删长浏览冻结",
)
_UNIT = {
    "k": 1024,
    "kb": 1024,
    "kib": 1024,
    "m": 1024**2,
    "mb": 1024**2,
    "mib": 1024**2,
    "g": 1024**3,
    "gb": 1024**3,
    "gib": 1024**3,
    "t": 1024**4,
    "tb": 1024**4,
    "tib": 1024**4,
    "p": 1024**5,
    "pb": 1024**5,
    "pib": 1024**5,
}
_SPECIAL_LEVEL = re.compile(
    r"vip|贵宾|貴賓|retiree|养老|uploader|发布员|發佈員|moderator|版主|admin|管理|"
    r"捐赠|捐贈|其它|其他|自定义|自定义等级|staff|donor",
    re.IGNORECASE,
)
_POINTS_LABEL = re.compile(
    r"^(?:做种积分|做種積分|种子积分|種子積分|seed\s*points?|bonus\s*points?)\s*[:：]?$",
    re.IGNORECASE,
)
_POINTS_INLINE = re.compile(
    r"(?:做种积分|做種積分|种子积分|種子積分)\s*[:：]?\s*(-?[\d,]+(?:\.\d+)?)"
)


class LevelEntry(BaseModel):
    name: str = ""
    weeks: float | None = None
    upload: float | None = None
    download: float | None = None
    ratio: float | None = None
    seed_points: float | None = None
    downgrade_ratio: float | None = None
    privileges: list[str] = []
    requirement: str = ""


class LevelInfo(BaseModel):
    site_id: str = ""
    site_name: str = ""
    current_level: str = ""
    current_index: int | None = None
    levels: list[LevelEntry] = []
    parsed: bool = False
    source_title: str = ""
    source_url: str = ""
    fetched_at: str = ""
    seed_points: float | None = None
    seed_points_at: str = ""
    message: str = ""


@dataclass
class _Parsed:
    levels: list[LevelEntry] = field(default_factory=list)
    source_title: str = ""
    source_url: str = ""

    def score(self) -> tuple[int, int]:
        with_privileges = sum(1 for level in self.levels if level.privileges)
        thresholds = sum(1 for level in self.levels if _has_threshold(level))
        return with_privileges, thresholds


def _clean(value: str) -> str:
    return " ".join(value.split())


def _has_threshold(level: LevelEntry) -> bool:
    return any(
        value is not None
        for value in (
            level.weeks,
            level.upload,
            level.download,
            level.ratio,
            level.seed_points,
        )
    )


def _norm_level(name: str) -> str:
    latin = re.findall(r"[A-Za-z][A-Za-z0-9 ]*", name)
    if latin:
        return re.sub(r"[^a-z0-9]", "", " ".join(latin).lower())
    return re.sub(r"[\s()（）]", "", name).lower()


def _cell_text(node: Any) -> str:
    text = _clean(_text(node))
    if not text:
        alts = [
            _clean(value)
            for value in node.xpath(".//img/@alt | .//img/@title")
            if _clean(value)
        ]
        text = " ".join(dict.fromkeys(alts))
    return text


def _level_name(text: str) -> str:
    name = _clean(text)
    if not name or len(name) > 40:
        return ""
    if re.search(
        r"\d+\s*(?:周|天|日)|分享率|积分|下载|上传|权限|可以|必须|注册|升级|降级|默认|邀请|免费|考核|做种|保留|封禁",
        name,
    ):
        return ""
    if name in {
        "等级名称",
        "等级",
        "用户等级",
        "用户等級",
        "级别",
        "等级名",
        "权限",
        "说明",
        "图标",
    }:
        return ""
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9 .'_&+-]{0,34}", name):
        return name
    if re.fullmatch(
        r"(?:[\u4e00-\u9fff]{1,8}[（(])?[A-Za-z][A-Za-z0-9 .'_&+-]{0,30}(?:[）)])?",
        name,
    ):
        return name
    if re.fullmatch(r"[\u4e00-\u9fff]{2,10}(?:[（(][A-Za-z0-9 ._-]{1,16}[）)])?", name):
        return name
    return ""


def _parse_traffic(text: str, label: str) -> float | None:
    match = re.search(
        rf"{label}(?:量)?\s*(?:至少|大于|超过|达到|需|须|不低于)?\s*([\d.,]+)\s*"
        r"(PiB|PB|TiB|TB|GiB|GB|MiB|MB|KiB|KB|[TPGMK])(?![A-Za-z])",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    try:
        number = float(match[1].replace(",", ""))
    except ValueError:
        return None
    return number * _UNIT.get(match[2].lower(), 1)


def _parse_requirement(text: str) -> LevelEntry | None:
    raw = _clean(text)
    translated = raw.translate(_TRAD_LEVEL)
    weeks: float | None = None
    match = re.search(
        r"注册(?:时间)?\s*(?:已|需|须)?\s*(?:至少|超过|满|大于|达到)?\s*(\d+(?:\.\d+)?)\s*周",
        translated,
    )
    if match:
        weeks = float(match[1])
    else:
        days_match = re.search(
            r"注册(?:时间)?\s*(?:已|需|须)?\s*(?:至少|超过|满|大于|达到)?\s*(\d+)\s*天",
            translated,
        )
        if days_match:
            weeks = round(int(days_match[1]) / 7, 2)
    upload = _parse_traffic(translated, r"上传量?")
    download = _parse_traffic(translated, r"下载量?")
    ratio: float | None = None
    ratio_match = re.search(
        r"分享率\s*(?:在|大于|至少|达到|不低于|高于|>|≥)?\s*([\d.]+)", translated
    )
    if ratio_match:
        try:
            ratio = float(ratio_match[1])
        except ValueError:
            ratio = None
    points: float | None = None
    points_match = re.search(
        r"(?:做种积分|种子积分)\s*(?:达到|大于|至少|超过|不低于|需|须)?\s*"
        r"([\d,]+(?:\.\d+)?)\s*(万|w)?",
        translated,
        re.IGNORECASE,
    )
    if points_match:
        try:
            points = float(points_match[1].replace(",", ""))
            if points_match[2]:
                points *= 10000
        except ValueError:
            points = None
    downgrade: float | None = None
    downgrade_match = re.search(
        r"分享率\s*(?:低于|小于)\s*([\d.]+)[^。；;]*?(?:降级)", translated
    ) or re.search(r"(?:低于|小于)\s*([\d.]+)[^。；;]*?(?:自动)?降级", translated)
    if downgrade_match:
        try:
            downgrade = float(downgrade_match[1])
        except ValueError:
            downgrade = None
    if all(value is None for value in (weeks, upload, download, ratio, points)):
        return None
    return LevelEntry(
        weeks=weeks,
        upload=upload,
        download=download,
        ratio=ratio,
        seed_points=points,
        downgrade_ratio=downgrade,
        requirement=raw[:200],
    )


def _is_upgrade_requirement(text: str) -> bool:
    translated = text.translate(_TRAD_LEVEL)
    return bool(
        re.search(
            r"注册(?:时间|已|需|须)?\s*(?:至少|超过|满|大于|达到)?\s*\d+(?:\.\d+)?\s*(?:周|天)"
            r"|升级至|必须注册|注册至少",
            translated,
        )
    )


def _looks_like_requirement(text: str) -> bool:
    return bool(
        re.search(
            r"必须注册|注册至少|注册时间|升级至|分享率大于|做种积分达到|注册超过|下载至少|上传至少",
            text,
        )
    )


def _split_privileges(text: str) -> list[str]:
    items: list[str] = []
    for part in re.split(r"[；;。]", _clean(text)):
        item = part.strip(" ，,、:：")
        if (
            len(item) < 2
            or len(item) > 120
            or _looks_like_requirement(item)
            or item in items
        ):
            continue
        items.append(item)
        if len(items) >= _MAX_PRIVILEGES:
            break
    return items


def _table_entries(
    root: Any,
) -> tuple[list[str], dict[str, LevelEntry], dict[str, tuple[str, list[str]]]]:
    order: list[str] = []
    requirements: dict[str, LevelEntry] = {}
    privileges: dict[str, tuple[str, list[str]]] = {}
    for row in root.xpath("//tr"):
        cells = [_cell_text(cell) for cell in row.xpath("./td|./th")]
        cells = [cell for cell in cells if cell]
        if len(cells) < 2:
            continue
        name = _level_name(cells[0])
        if not name:
            continue
        rest = " ".join(cells[1:])
        key = _norm_level(name)
        if not key:
            continue
        requirement = _parse_requirement(rest)
        if requirement is not None and _is_upgrade_requirement(rest):
            requirement.name = name
            if key not in requirements:
                order.append(key)
            requirements[key] = requirement
            continue
        if requirement is not None:
            requirement = None
        if _looks_like_requirement(rest):
            continue
        items = _split_privileges(rest)
        if items:
            privileges[key] = (name, items)
    return order, requirements, privileges


def _flatten_lines(root: Any) -> list[str]:
    clone = copy.deepcopy(root)
    for node in clone.xpath("//script|//style|//noscript|//template"):
        parent = node.getparent()
        if parent is not None:
            parent.remove(node)
    for node in clone.xpath(
        "//br|//li|//p|//div|//td|//th|//tr|//h1|//h2|//h3|//h4|//dt|//dd"
    ):
        node.text = "\n" + (node.text or "")
        node.tail = "\n" + (node.tail or "")
    return [
        _clean(line)
        for line in re.split(r"[\r\n]+", "".join(clone.itertext()))
        if _clean(line)
    ]


def _paragraph_entries(root: Any) -> tuple[list[str], dict[str, LevelEntry]]:
    order: list[str] = []
    requirements: dict[str, LevelEntry] = {}
    lines = _flatten_lines(root)
    for index, line in enumerate(lines):
        match = re.match(
            r"^升级至\s*([A-Za-z][A-Za-z0-9 .'_+-]{1,30}|[\u4e00-\u9fff]{2,10})\s*(.*)$",
            line,
        )
        if not match:
            continue
        name = match[1].strip()
        key = _norm_level(name)
        if not key or key in requirements:
            continue
        candidate = _parse_requirement(match[2]) if match[2] else None
        if candidate is None:
            for following in lines[index + 1 : index + 4]:
                if following.startswith("升级至"):
                    break
                candidate = _parse_requirement(following)
                if candidate is not None:
                    break
        if candidate is not None:
            candidate.name = name
            order.append(key)
            requirements[key] = candidate
    return order, requirements


def _parse_page(root: Any) -> list[LevelEntry]:
    order, requirements, privileges = _table_entries(root)
    line_order, line_requirements = _paragraph_entries(root)
    for key in line_order:
        if key not in requirements:
            order.append(key)
            requirements[key] = line_requirements[key]
    levels: list[LevelEntry] = []
    for key in ("peasant", "user"):
        if key in privileges and key not in requirements:
            name, items = privileges[key]
            levels.append(LevelEntry(name=name, privileges=items))
    for key in order:
        entry = requirements[key]
        if key in privileges:
            entry.privileges = privileges[key][1]
        levels.append(entry)
    return levels


def _read_rules(host_site: Any) -> tuple[list[LevelEntry], str, str, str]:
    base = homepage(getattr(host_site, "url", ""))
    if not base.startswith("https://"):
        return [], "", "", "站点缺少有效的 HTTPS 地址"
    if not str(getattr(host_site, "cookie", "") or "").strip():
        return [], "", "", "缺少站点登录信息"
    base_host = urlsplit(base).hostname or ""
    ua = host_site.ua or settings.SITE_USER_AGENT
    proxies = settings.PROXY if host_site.proxy else None
    best: _Parsed | None = None
    fallback_url = ""
    try:
        with ExitStack() as stack:
            client = stack.enter_context(
                closing(
                    RequestUtils(
                        cookies=host_site.cookie,
                        ua=ua,
                        proxies=proxies,
                        timeout=8,
                        verify=True,
                        accept_type="text/html",
                    )
                )
            )
            anon: Any = None

            def client_for(url: str) -> Any:
                nonlocal anon
                host = urlsplit(url).hostname or ""
                if official._same_site(host, base_host):
                    return client
                if anon is None:
                    anon = stack.enter_context(
                        closing(
                            RequestUtils(
                                cookies=None,
                                ua=ua,
                                proxies=proxies,
                                timeout=8,
                                verify=True,
                                accept_type="text/html",
                            )
                        )
                    )
                return anon

            home, issue = official._get(client, base)
            if issue is not None:
                return [], "", "", f"首页读取失败（{issue}）"
            links = official._links(home, base, base)
            budget = 4
            done: set[str] = set()
            while budget > 0:
                pending = [
                    url for url in links if url not in done and links[url][0] != 0
                ]
                if not pending:
                    break
                url = min(pending, key=lambda item: _fetch_rank(item, links[item]))
                done.add(url)
                kind = links[url][0]
                budget -= 1
                root, issue = official._get(client_for(url), url)
                if issue is not None:
                    continue
                if not fallback_url:
                    fallback_url = url
                levels = _parse_page(root)
                if levels:
                    parsed = _Parsed(
                        levels=levels,
                        source_title=official._TITLES[kind],
                        source_url=url,
                    )
                    if best is None or parsed.score() > best.score():
                        best = parsed
                    if parsed.score()[0] and parsed.score()[1] >= 2:
                        break
                if official._crawl(url, kind, base_host):
                    for found, info in official._links(root, url, base).items():
                        old = links.get(found)
                        if old is None or official._rank(found, info) < official._rank(
                            found, old
                        ):
                            links[found] = info
    except (OSError, ValueError, TypeError, RuntimeError, etree.LxmlError):
        return [], "", fallback_url, "站规核验异常"
    if best and best.levels:
        return best.levels, best.source_title or "站点等级规则", best.source_url, ""
    return [], "", fallback_url, "未解析到本站等级规则"


def _fetch_rank(
    url: str, info: tuple[int, str, int, bool]
) -> tuple[int, int, int, int, str]:
    # 等级信息优先看 FAQ 与等级页，其次才是规则页。
    kind = info[0]
    return (
        info[2],
        0 if kind in (2, 3) else 1,
        kind,
        len(urlsplit(url).path),
        url,
    )


def read_level_rules(host_site: Any) -> tuple[list[LevelEntry], str, str, str]:
    """读取站点 FAQ/规则/Wiki 中的等级门槛与权限。"""
    return _read_rules(host_site)


def match_current(levels: list[LevelEntry], current: str) -> int | None:
    key = _norm_level(current)
    if not key:
        return None
    for index, level in enumerate(levels):
        if _norm_level(level.name) == key:
            return index
    for index, level in enumerate(levels):
        name = _norm_level(level.name)
        if name and (name.startswith(key) or key.startswith(name)):
            return index
    return None


def _parse_seed_points(root: Any) -> float | None:
    for row in root.xpath("//tr"):
        cells = row.xpath("./td|./th")
        for index, cell in enumerate(cells[:-1]):
            label = _clean(_text(cell))
            if not _POINTS_LABEL.match(label):
                continue
            match = re.search(r"(-?[\d,]+(?:\.\d+)?)", _clean(_text(cells[index + 1])))
            if not match:
                continue
            try:
                return float(match[1].replace(",", ""))
            except ValueError:
                continue
    match = _POINTS_INLINE.search(_clean(_text(root)))
    if match:
        try:
            return float(match[1].replace(",", ""))
        except ValueError:
            return None
    return None


def read_seed_points(
    host_site: Any,
    userid: str = "",
    username: str = "",
    today: date | None = None,
) -> tuple[float | None, str, str]:
    """只读个人中心页面中的做种积分。"""
    base = homepage(getattr(host_site, "url", ""))
    if base.startswith("http://"):
        base = "https://" + base[len("http://") :]
    if not base.startswith("https://"):
        return None, "", "站点缺少有效的 HTTPS 地址"
    if not str(getattr(host_site, "cookie", "") or "").strip():
        return None, "", "缺少站点登录信息"
    userid = str(userid or "").strip()
    username = str(username or "").strip()
    candidates = _candidate_urls(base, userid, username)
    if not candidates or (not userid and not username):
        return None, "", "缺少有效账号快照"
    now = today or plugin_now().date()
    message = "暂时无法读取站点个人中心"
    try:
        with closing(
            RequestUtils(
                cookies=host_site.cookie,
                ua=host_site.ua or settings.SITE_USER_AGENT,
                proxies=settings.PROXY if host_site.proxy else None,
                timeout=8,
                verify=True,
                accept_type="text/html",
            )
        ) as client:
            for url in candidates:
                try:
                    response = client.get_res(url=url, allow_redirects=False)
                except _READ_EXCEPTIONS:
                    continue
                if response is None:
                    continue
                status = getattr(response, "status_code", 0)
                if status in (301, 302, 303, 307, 308):
                    if _redirects_to_login(response):
                        message = "站点登录状态已失效，请更新站点 Cookie"
                    continue
                if status != 200:
                    continue
                html = RequestUtils.get_decoded_html_content(response)
                if not isinstance(html, str) or not html.strip():
                    continue
                root = _clean_root(html)
                if root is None:
                    continue
                if not _looks_logged_in(root, userid, username):
                    message = "站点登录状态已失效，请更新站点 Cookie"
                    continue
                if not _identity_matches(root, userid, username):
                    message = "无法核实个人中心账号与当前快照一致"
                    continue
                value = _parse_seed_points(root)
                if value is not None:
                    return value, now.isoformat(), ""
                message = "个人中心未显示做种积分"
    except (OSError, ValueError, TypeError, RuntimeError, etree.LxmlError):
        return None, "", "读取站点个人中心失败"
    return None, "", message


def latest_account(rows: Any) -> tuple[str, str]:
    """从站点历史快照行中取最近一次有效账号标识。"""
    try:
        ordered = sorted(
            rows or [],
            key=lambda row: (
                getattr(row, "updated_day", "") or "",
                getattr(row, "updated_time", "") or "",
                getattr(row, "id", 0) or 0,
            ),
            reverse=True,
        )
    except (TypeError, ValueError, AttributeError):
        return "", ""
    for row in ordered:
        if getattr(row, "err_msg", None) or not getattr(row, "userid", None):
            continue
        return str(row.userid), str(getattr(row, "username", "") or "")
    return "", ""


def cache_fresh(fetched_at: str, parsed: bool, now: datetime) -> bool:
    try:
        saved = datetime.fromisoformat(fetched_at)
    except (ValueError, TypeError):
        return False
    days = CACHE_DAYS if parsed else FAIL_CACHE_DAYS
    try:
        age = (now - saved).total_seconds()
    except TypeError:
        return False
    return 0 <= age < timedelta(days=days).total_seconds()
