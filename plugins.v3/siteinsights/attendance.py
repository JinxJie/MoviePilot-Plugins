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
            # 移除图标/隐藏元素时保留其后的文本。
            tail = hidden.tail
            if tail:
                previous = hidden.getprevious()
                if previous is not None:
                    previous.tail = (previous.tail or "") + tail
                else:
                    parent.text = (parent.text or "") + tail
            parent.remove(hidden)
    signals: set[bool] = set()
    positive = False
    negative = False
    action_negative = False
    translations = str.maketrans("簽還經點擊補領", "签还经点击补领")
    for node in root.xpath(
        "//a | //button | //input[@type='button' or @type='submit'] | //div[not(*)] | "
        "//shark-icon-button | //span | //b | //strong | //p | //font | //em | //small | "
        "//label | //li | "
        "//*[@id='sign_in' or @id='signed' or @id='showup' or @id='attendance-wrap']"
    ):
        label = (
            "".join(node.itertext()).strip()
            or node.get("value")
            or node.get("title")
            or node.get("aria-label")
            or ""
        )
        label = re.sub(r"\s+", "", label).translate(translations)
        label = label.strip("[]【】()（）")
        if not label or len(label) > 60:
            continue
        if re.search(
            r"(?:已(?:经)?(?:签到|打卡)|签到成功|打卡成功|签到已得|签到已领|签到得)",
            label,
        ):
            positive = True
            signals.add(True)
        elif (
            re.fullmatch(r"(?:今日|今天)?(?:尚|还)?未(?:签到|打卡)[!！。]?", label)
            or node.tag in ("a", "button", "input", "shark-icon-button")
            and re.fullmatch(
                r"(?:点击|立即|我要|今日|去|马上)?(?:签到|打卡)[!！]?", label
            )
        ):
            negative = True
            signals.add(False)
            # 明确的签到按钮与已签到状态冲突时保持未知；普通导航链接不覆盖已签到状态。
            if node.tag in ("button", "input", "shark-icon-button") or node.get(
                "id"
            ) in ("showup", "sign_in"):
                action_negative = True
    if not positive:
        whole = re.sub(r"\s+", "", "".join(root.itertext())).translate(translations)
        if re.search(r"签到已得\d+", whole):
            positive = True
            signals.add(True)
    if positive and action_negative:
        return None
    if positive:
        return True
    if negative:
        return False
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
