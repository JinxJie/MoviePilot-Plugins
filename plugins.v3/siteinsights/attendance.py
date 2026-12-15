"""只读核验登录后首页上的今日签到标记。"""

import re
from contextlib import closing
from hashlib import sha256
from threading import Lock
from time import monotonic
from typing import Any

from app.sdk.config import settings
from app.sdk.network import RequestUtils, SiteUtils
from lxml import etree
from pydantic import BaseModel

from .statistics import homepage


class Attendance(BaseModel):
    site_id: str
    today: str
    signed_today: bool | None = None


def parse_homepage(text: str) -> bool | None:
    # SiteUtils.is_checkin 会把找不到按钮当作成功，无法区分不支持签到的站点。
    if not text or not SiteUtils.is_logged_in(text):
        return None
    root = etree.HTML(text)
    if root is None:
        return None
    for hidden in root.xpath(
        "//*[@hidden or @aria-hidden='true' or self::template or self::script or self::style or @style]"
    ):
        if (
            hidden.tag not in ("template", "script", "style")
            and "hidden" not in hidden.attrib
            and hidden.get("aria-hidden") != "true"
            and not re.search(
                r"(?:display:\s*none|visibility:\s*hidden)",
                hidden.get("style", ""),
                re.IGNORECASE,
            )
        ):
            continue
        parent = hidden.getparent()
        if parent is not None:
            parent.remove(hidden)
    signals: set[bool] = set()
    translations = str.maketrans("簽還經點擊", "签还经点击")
    for node in root.xpath(
        "//a | //button | //input[@type='button' or @type='submit'] | //div[not(*)] | "
        "//shark-icon-button | //span | //b | //strong | //*[@id='sign_in' or @id='signed']"
    ):
        label = (
            "".join(node.itertext()).strip()
            or node.get("value")
            or node.get("title")
            or node.get("aria-label")
            or ""
        )
        label = re.sub(r"\s+", "", label).translate(translations)
        if re.fullmatch(
            r"(?:今日|今天)?(?:已(?:经)?(?:签到|打卡)|签到成功|打卡成功)[!！。]?", label
        ) or re.match(r"(?:今日|今天)?(?:已签到[，,]?)?签到已得\d", label):
            signals.add(True)
        elif (
            re.fullmatch(r"(?:今日|今天)?(?:尚|还)?未(?:签到|打卡)[!！。]?", label)
            or node.tag in ("a", "button", "input", "shark-icon-button")
            and re.fullmatch(
                r"(?:点击|立即|我要|每日|今日|去)?(?:签到|打卡)[!！]?", label
            )
        ):
            signals.add(False)
    return signals.pop() if len(signals) == 1 else None


def read_homepage(site: Any, url: str) -> bool | None:
    with closing(
        RequestUtils(
            cookies=site.cookie,
            ua=site.ua or settings.SITE_USER_AGENT,
            proxies=settings.PROXY if site.proxy else None,
            timeout=6,
            verify=True,
            accept_type="text/html",
        )
    ) as client:
        response = client.get_res(url=url, allow_redirects=False)
        if response is None or response.status_code != 200:
            return None
        return parse_homepage(RequestUtils.get_decoded_html_content(response))


class AttendanceChecks:
    """按实例、站点和账号短暂复用结果。同一站点并发打开时只请求一次。"""

    def __init__(self) -> None:
        self._locks: dict[str, Lock] = {}
        self._cache: dict[str, tuple[tuple[str, str, bytes], float, bool | None]] = {}

    def check(self, site: Any, result: Attendance, refresh: bool) -> None:
        url = homepage(site.url)
        if not url.startswith("https://") or not (site.cookie or "").strip():
            return
        key = (result.today, url, sha256(site.cookie.encode()).digest())
        started = monotonic()
        with self._locks.setdefault(result.site_id, Lock()):
            cached = self._cache.get(result.site_id)
            if cached and cached[0] == key:
                age = started - cached[1]
                if age <= 0 or (not refresh and age < 60):
                    result.signed_today = cached[2]
                    return
            try:
                result.signed_today = read_homepage(site, url)
            except (OSError, ValueError, TypeError, RuntimeError, etree.LxmlError):
                result.signed_today = None
            self._cache[result.site_id] = (key, monotonic(), result.signed_today)
