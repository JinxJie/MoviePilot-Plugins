"""只读核验登录后首页上的今日签到标记，不执行任何签到操作。"""

import re
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from threading import Lock
from time import monotonic
from typing import Any
from urllib.parse import urljoin, urlsplit

from app.sdk.config import settings
from app.sdk.network import RequestUtils, SiteUtils
from lxml import etree
from pydantic import BaseModel

from . import tnode
from .api_sites import read_api_user
from .proxy import proxy_for
from .statistics import homepage


class Attendance(BaseModel):
    site_id: str
    today: str
    signed_today: bool | None = None
    state: str = ""
    message: str = ""


@dataclass(frozen=True)
class AttendanceRead:
    signed: bool | None = None
    state: str = "unknown"
    message: str = ""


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
            r"(?:已(?:经)?(?:签到|打卡)|签到成功|打卡成功|签到已得|签到已领|"
            r"今天已经签过到|今天已签过到)",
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


_SECONDARY_HREF = re.compile(
    r"(?:^|/)(?:bakatest\.php|attendance\.php\?(?:[^#]*&)?type=list)(?:[?#&]|$)",
    re.IGNORECASE,
)


def _secondary_links(html: str, base: str) -> list[str]:
    """只跟随同站签到/签到记录页，避免把导航链接或外站地址当签到凭据。"""
    root = etree.HTML(html)
    if root is None:
        return []
    host = urlsplit(base).netloc.lower()
    links: list[str] = []
    for href in root.xpath("//a/@href"):
        if not isinstance(href, str) or not _SECONDARY_HREF.search(href.strip()):
            continue
        target = urljoin(base, href.strip())
        parts = urlsplit(target)
        if parts.scheme != "https" or parts.netloc.lower() != host:
            continue
        if target not in links:
            links.append(target)
    return links[:3]


def parse_attendance_page(text: str, today: str = "", url: str = "") -> bool | None:
    """解析只读签到页/签到记录页；只在页面给出明确状态时返回布尔值。"""
    if not text or not SiteUtils.is_logged_in(text):
        return None
    root = etree.HTML(text)
    if root is None:
        return None
    for hidden in root.xpath(
        "//script | //style | //template | //*[@hidden or @aria-hidden='true']"
    ):
        parent = hidden.getparent()
        if parent is not None:
            parent.remove(hidden)
    for hidden in root.xpath("//*[@style]"):
        if re.search(
            r"(?:display:\s*none|visibility:\s*hidden)",
            hidden.get("style", ""),
            re.IGNORECASE,
        ):
            parent = hidden.getparent()
            if parent is not None:
                parent.remove(hidden)
    translations = str.maketrans("簽還經點擊補領", "签还经点击补领")
    whole = re.sub(r"\s+", "", "".join(root.itertext())).translate(translations)
    # 明确写“今天/今日”的状态优先；历史记录里的“签到已得”不能当作今日已签。
    if re.search(
        r"(?:(?:今天|今日)(?:已经|已)(?:签到|打卡|签过到)|"
        r"今天已经签过到了|今天已签过到|已连续\d+天签到)",
        whole,
    ):
        return True
    dates = set()
    if today:
        for match in re.finditer(
            r"(?:签到日|签到时间|签到日期|簽到日|簽到時間)[:：]?\s*"
            r"(20\d{2})[-/.年]?(\d{1,2})[-/.月]?(\d{1,2})",
            whole,
        ):
            dates.add(
                f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"
            )
        if dates:
            return today in dates
    if re.search(
        r"(?:今天|今日)?已(?:经)?(?:签到|打卡)|签到成功|打卡成功|"
        r"签到已得\d+|签到已领",
        whole,
    ):
        return True
    for node in root.xpath(
        "//input[@type='submit' or @type='button'] | //button | "
        "//*[@id='sign_in' or @id='signed' or @id='showup']"
    ):
        label = (
            node.get("value")
            or "".join(node.itertext())
            or node.get("title")
            or node.get("aria-label")
            or ""
        )
        label = re.sub(r"\s+", "", label).translate(translations).strip("[]【】()（）")
        if label in {"签到", "立即签到", "每日签到", "打卡", "立即打卡"}:
            return False
    if re.search(
        r"(?:您|你)?(?:今天|今日)(?:尚未|还未|未)(?:签到|打卡)|"
        r"(?:尚未|还未)(?:签到|打卡)|今天还没有签到",
        whole,
    ):
        return False
    if "bakatest.php" in url.lower():
        # 答题签到页未出现已签到提示时视为今天尚未签到。
        return False
    return None


def _get_page(client: Any, url: str) -> tuple[str, str, int]:
    """GET 页面：网络失败重试一次，只跟随同站 HTTPS 重定向。"""
    current = url
    for _ in range(3):
        response = client.get_res(url=current, allow_redirects=False)
        if response is None:
            response = client.get_res(url=current, allow_redirects=False)
            if response is None:
                return "", "", 0
        status = getattr(response, "status_code", None)
        if status in (301, 302, 303, 307, 308):
            headers = getattr(response, "headers", None)
            location = headers.get("Location") if hasattr(headers, "get") else None
            if not isinstance(location, str) or not location.strip():
                return "", "", int(status)
            target = urljoin(current, location.strip())
            current_parts, target_parts = urlsplit(current), urlsplit(target)
            if (
                target_parts.scheme != "https"
                or target_parts.netloc.lower() != current_parts.netloc.lower()
            ):
                return "", "", int(status)
            current = target
            continue
        if status != 200:
            return "", "", int(status or 0)
        html = RequestUtils.get_decoded_html_content(response)
        return (html if isinstance(html, str) else ""), current, 200
    return "", "", 0


def read_homepage_detail(
    site: Any, url: str, today: str = "", use_system_proxy: bool = False
) -> AttendanceRead:
    """只读访问首页与同站签到页，返回签到状态及可读原因。"""
    with closing(
        RequestUtils(
            cookies=site.cookie,
            ua=site.ua or settings.SITE_USER_AGENT,
            proxies=proxy_for(site, use_system_proxy),
            timeout=10,
            verify=True,
            accept_type="text/html",
        )
    ) as client:
        html, final, status = _get_page(client, url)
        if not html:
            if status == 404:
                return AttendanceRead(
                    state="unsupported", message="站点首页不存在（HTTP 404）"
                )
            if 300 <= status < 400:
                return AttendanceRead(
                    state="unreachable", message="站点首页发生跨站跳转"
                )
            if status == 0:
                return AttendanceRead(state="unreachable", message="站点访问失败或超时")
            return AttendanceRead(
                state="unreachable", message=f"站点首页返回 HTTP {status}"
            )
        if not SiteUtils.is_logged_in(html):
            return AttendanceRead(
                state="logged_out", message="站点登录状态已失效，请更新 Cookie"
            )
        result = parse_homepage(html)
        if result is True:
            return AttendanceRead(
                signed=True, state="signed", message="站点首页显示今日已签到"
            )
        if result is False:
            return AttendanceRead(
                signed=False, state="unsigned", message="站点首页显示今日未签到"
            )
        links = _secondary_links(html, final or url) if today else []
        if not links:
            return AttendanceRead(
                state="unsupported", message="站点首页未发现签到入口或明确签到状态"
            )
        visited = False
        last_issue = ""
        for target in links:
            page, _, page_status = _get_page(client, target)
            if not page:
                last_issue = f"HTTP {page_status}" if page_status else "访问失败"
                continue
            if not SiteUtils.is_logged_in(page):
                return AttendanceRead(
                    state="logged_out", message="站点登录状态已失效，请更新 Cookie"
                )
            visited = True
            parsed = parse_attendance_page(page, today, target)
            if parsed is True:
                return AttendanceRead(
                    signed=True, state="signed", message="站点签到页显示今日已签到"
                )
            if parsed is False:
                return AttendanceRead(
                    signed=False, state="unsigned", message="站点签到页显示今日未签到"
                )
        if visited:
            return AttendanceRead(state="unknown", message="站点签到页未给出明确状态")
        return AttendanceRead(
            state="unsupported",
            message=f"站点签到页不可用（{last_issue or 'HTTP 404'}）",
        )


def read_homepage(
    site: Any, url: str, today: str = "", use_system_proxy: bool = False
) -> bool | None:
    return read_homepage_detail(site, url, today, use_system_proxy).signed


class AttendanceChecks:
    """按实例、站点和账号短暂复用结果。同一站点并发打开时只请求一次。"""

    def __init__(self) -> None:
        self._locks: dict[str, Lock] = {}
        self._cache: dict[
            str, tuple[tuple[str, str, bytes], float, AttendanceRead]
        ] = {}

    @staticmethod
    def _api_outcome(api: Any, domain: str, today: str) -> AttendanceRead | None:
        if api.error:
            return None
        if api.signed_today is not None:
            return AttendanceRead(
                signed=api.signed_today,
                state="signed" if api.signed_today else "unsigned",
                message=api.sign_message
                or (
                    "站点 API 显示今日已签到"
                    if api.signed_today
                    else "站点 API 显示今日未签到"
                ),
            )
        if domain == "colapt.com" and api.last_active:
            if api.last_active[:10] == today:
                return AttendanceRead(
                    signed=True,
                    state="signed",
                    message="可乐PT 登录自动签到，最近活跃为今天",
                )
            return AttendanceRead(
                signed=False,
                state="unsigned",
                message="可乐PT 最近活跃不是今天，今日未签到",
            )
        return None

    def check(
        self,
        site: Any,
        result: Attendance,
        refresh: bool,
        use_system_proxy: bool = False,
    ) -> None:
        url = homepage(site.url)
        if url.startswith("http://"):
            # 站点配置仍为 HTTP 时只读核验尝试同主机 HTTPS，Cookie 不经过明文连接。
            url = "https://" + url[len("http://") :]
        if not url.startswith("https://"):
            result.state, result.message = "unreachable", "站点地址无效或需要 HTTPS"
            return
        cookie = str(getattr(site, "cookie", "") or "").strip()
        apikey = str(getattr(site, "apikey", "") or "").strip()
        if not cookie and not apikey:
            result.state, result.message = "no_cookie", "站点未配置 Cookie"
            return
        key = (
            result.today,
            url,
            sha256(f"{cookie}\0{apikey}".encode()).digest(),
            use_system_proxy,
        )
        started = monotonic()
        domain = (urlsplit(url).hostname or "").lower().removeprefix("www.")
        with self._locks.setdefault(result.site_id, Lock()):
            cached = self._cache.get(result.site_id)
            if cached and cached[0] == key:
                age = started - cached[1]
                outcome = cached[2]
                # 今日已确认签到后状态不会回退，重复刷新直接复用，减少全量刷新请求。
                if age <= 0 or outcome.signed is True or (not refresh and age < 900):
                    result.signed_today = outcome.signed
                    result.state, result.message = outcome.state, outcome.message
                    return
            if tnode.is_tnode(site):
                tnode_user = tnode.read_user(site, use_system_proxy)
                if tnode_user is not None:
                    if tnode_user.ok:
                        outcome = AttendanceRead(
                            state="unsupported",
                            message="TNode 站点 API 未提供签到状态",
                        )
                    else:
                        outcome = AttendanceRead(
                            state="api_error",
                            message=tnode_user.error or "站点 API 请求失败",
                        )
                    result.signed_today = outcome.signed
                    result.state, result.message = outcome.state, outcome.message
                    self._cache[result.site_id] = (key, monotonic(), outcome)
                    return
            api = read_api_user(site, use_system_proxy) if apikey else None
            outcome: AttendanceRead | None = (
                self._api_outcome(api, domain, result.today)
                if api is not None
                else None
            )
            if outcome is None:
                if api is not None and api.error and not cookie:
                    outcome = AttendanceRead(state="api_error", message=api.error)
                elif api is not None and api.ok and not cookie:
                    outcome = AttendanceRead(
                        state="unsupported",
                        message=api.sign_message or "站点 API Key 未提供签到状态",
                    )
                else:
                    try:
                        web = read_homepage_detail(
                            site, url, result.today, use_system_proxy
                        )
                    except (
                        OSError,
                        ValueError,
                        TypeError,
                        RuntimeError,
                        etree.LxmlError,
                    ):
                        web = AttendanceRead(
                            state="unreachable", message="站点访问失败或超时"
                        )
                    if web.signed is not None:
                        outcome = web
                    elif api is not None and api.error:
                        outcome = AttendanceRead(state="api_error", message=api.error)
                    elif api is not None and api.ok:
                        outcome = AttendanceRead(
                            state="unsupported",
                            message=api.sign_message or "站点 API Key 未提供签到状态",
                        )
                    else:
                        outcome = web
            result.signed_today = outcome.signed
            result.state, result.message = outcome.state, outcome.message
            self._cache[result.site_id] = (key, monotonic(), outcome)
