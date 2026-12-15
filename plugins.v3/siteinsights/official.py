"""仅从站内公开的规则条款提取保号依据，不保存页面或判断账号状态。"""

import re
from contextlib import closing
from typing import Any
from urllib.parse import urljoin, urlsplit

from app.sdk.config import settings
from app.sdk.network import RequestUtils
from lxml import etree
from pydantic import BaseModel


class Evidence(BaseModel):
    title: str = ""
    url: str = ""
    quotes: list[str] = []


class Official(BaseModel):
    normal_days: int | None = None
    parked_days: int | None = None
    exempt_min_level: str = ""
    parked_exempt_min_level: str = ""
    levels: list[str] = []
    zero_days: int | None = None
    action: str = ""
    browser_only: bool = False
    conflict: bool = False
    sources: list[Evidence] = []


_TITLES = ("保号公告", "站规", "FAQ", "用户等级")
_PATH = re.compile(
    r"/(rules?|site_rules|faq|help|wiki|levels?|ranks?|userclasses|classes|"
    r"news|announcements?|notices?)(?:\.(?:php|html?)|/\d{1,10})?/?",
    re.IGNORECASE,
)
_TOPIC = re.compile(
    r"保[号號]|不活[跃躍]|非活[跃躍]|未登|[账帳帐][号號戶户].{0,6}(?:清理|保留|封禁|刪除|删除)|封存"
)
_PRIVATE = re.compile(
    r"[@=/\\]|\d{6}|[a-z0-9_-]{20}|cookie|token|passkey|密码|密碼|邮箱|用[户戶]名|昵称|欢迎|歡迎|您[好已的]|\b(?:uid|ip|username)\b|\d+\.\d+\.\d+\.\d+",
    re.IGNORECASE,
)


def _links(root: Any, page: str, base: str) -> dict[str, tuple[int, str]]:
    """只接受已知文档路由和数字文档 ID，不透传标题、片段或任意参数。"""
    links = {}
    for anchor in root.xpath("//a[@href and not(@onclick) and not(@download)]"):
        href = anchor.get("href").strip()
        if not href or len(href) > 256 or re.search(r"[\s\\%\x00-\x1f]", href):
            continue
        try:
            url = urljoin(page, href).split("#", 1)[0]
            parts = urlsplit(url)
        except ValueError:
            continue
        route = _PATH.fullmatch(parts.path)
        if not url.startswith(base) or not route or url == page:
            continue
        if parts.query and not re.fullmatch(
            r"(?:id|newsid|faqid|cat|section)=\d{1,10}", parts.query
        ):
            continue
        name = route[1].lower()
        label = "".join(anchor.itertext()) + " " + anchor.get("title", "")
        date = ""
        if name.startswith(("news", "announcement", "notice")):
            if not _TOPIC.search(label):
                continue
            kind = 0
            stamp = re.search(r"(20\d\d)[年./-]?(\d{2})[月./-]?(\d{2})", label)
            date = "".join(stamp.groups()) if stamp else ""
        elif "rule" in name:
            kind = 1
        elif name in {"faq", "help", "wiki"}:
            kind = 2
        else:
            kind = 3
        links[url] = kind, date
    return links


def _get(client: RequestUtils, url: str) -> Any:
    from .retention_profile import _clean_root

    try:
        res = client.get_res(url=url, allow_redirects=False)
        if res is None or res.status_code != 200 or getattr(res, "url", url) != url:
            return None
        mime = (
            getattr(res, "headers", {}).get("Content-Type", "text/html").split(";")[0]
        )
        if mime.strip().lower() not in ("text/html", "application/xhtml+xml"):
            return None
        html = RequestUtils.get_decoded_html_content(res)
        if not isinstance(html, str) or len(html) > 2_000_000:
            return None
        root = _clean_root(html)
        if root is None or root.xpath('//input[@type="password"]'):
            return None
        for node in root.xpath("//head|//form|//noscript|//iframe|//footer|//textarea"):
            node.getparent().remove(node)
        return root
    except (OSError, ValueError, TypeError, RuntimeError, etree.LxmlError):
        return None


_LOGIN = r"登[录錄陆陸入]|访问本站|訪問本站"
_ABSENT = re.compile(rf"(?:未曾?|没有|沒有|不|无|無)\s*(?:再|曾经)?(?:{_LOGIN})")
_DAY = re.compile(r"(?<![\d.])([1-9]\d{0,3})\s*[天日]")
_PARK = re.compile(r"封存|停放|停泊|挂起|掛起|休眠|parked", re.IGNORECASE)
_LEVEL = r"(?:[A-Za-z][A-Za-z-]{0,14}(?: [A-Za-z][A-Za-z-]{0,14}){0,2}|[\u4e00-\u9fff]{2,10}?)"
_THRESHOLD = re.compile(
    rf"(?:等级为|等级达到|等级|达到)?({_LEVEL})\s*(?:及其以上|及以上|或以上|或更高|及更高|以上)"
)
_EXEMPT = re.compile(
    r"永久(?:性)?(?:保留|有效|免|不)|永不(?:被)?(?:删除|封禁|清理)|不(?:会|會)(?:被)?(?:删除|封禁|清理)|免(?:除)?登[录錄陆陸入]|无[需须]登[录錄陆陸入]"
)
_ACTION = re.compile(r"封禁|禁用|封号|删除|清理|禁封|停用|冻结|注销")
_ORDER = re.compile(
    r"等级(?:顺序|排序|列表)?\s*[：:]?\s*[（(]?(?:由|从)?低(?:到|至|→)高[）)]?\s*[：:]?\s*(.+)"
)
_TRAD = str.maketrans(
    "戶帳號刪長瀏覽註冊無傳載為級從順凍結會僅須連續經過錄陸",
    "户账号删长浏览注册无传载为级从顺冻结会仅须连续经过录陆",
)


def _facts(quote: str) -> dict[str, Any]:
    text = quote.translate(_TRAD).rstrip("。；; ")
    if order := _ORDER.search(text):
        levels = re.split(r"\s*(?:→|->|＜|<|、|，|,)\s*", order[1])
        if (
            len(levels) >= 2
            and len(set(levels)) == len(levels)
            and all(re.fullmatch(_LEVEL, level) for level in levels)
        ):
            return {"levels": levels}
    if re.search(
        r"不予|不被|免于|并非|取消|不再|例如|举例|不适用|不代表|不保证|不一定|并不|不需要|无需使用|不必|申诉|解封|种子|做种|考核|分享率|邀请|日志保留",
        text,
    ):
        return {}
    facts: dict[str, Any] = {}
    if re.search(
        r"登[录陆入].{0,10}(?:是指|仅指|只认|必须|需使用).{0,10}浏览器|(?:必须|仅限|只能|只有|只认可).{0,8}浏览器.{0,8}登[录陆入]",
        text,
    ):
        facts["browser_only"] = True
    parked = _PARK.search(
        re.sub(rf"(?:未|不|非|没有|无)(?:进行|开启)?(?:{_PARK.pattern})", "", text)
    )
    if _EXEMPT.search(text) and (level := _THRESHOLD.search(text)):
        facts["parked_exempt_min_level" if parked else "exempt_min_level"] = level[1]
        return facts
    days = _DAY.findall(text)
    if (
        len(days) != 1
        or int(days[0]) > 3650
        or re.search(r"不会|不封禁|不删除|不清理|不禁用|永不|不作|永久保留", text)
    ):
        return facts
    action = _ACTION.search(text)
    if (
        "注册" in text
        and re.search(
            r"(?:无(?:任何)?|零|0)流量|流量.{0,5}[0零]|上传.{0,6}下载.{0,6}[0零]", text
        )
        and action
    ):
        facts["zero_days"] = int(days[0])
    elif not re.search(r"注册|流量|新手", text) and (
        (_ABSENT.search(text) and action)
        or re.search(
            r"(?:每|至少|必须|须|需).{0,8}[天日].{0,12}登[录陆入].{0,6}(?:一|1)次", text
        )
    ):
        facts["parked_days" if parked else "normal_days"] = int(days[0])
        if action:
            facts["action"] = action[0]
    return facts


def _extract(root: Any, source: Evidence, result: Official) -> None:
    # 分行保留行内标签间的原文，避免把相邻单元格或导航中的个人资料拼到条款里。
    for node in root.xpath(
        '//nav|//header|//aside|//a[contains(@href,"userdetails")]|//a[contains(@href,"/users/")]'
    ):
        node.getparent().remove(node)
    for node in root.xpath("//br|//li|//p|//div|//td|//th|//h1|//h2|//h3|//h4"):
        node.text = "\n" + (node.text or "")
        node.tail = "\n" + (node.tail or "")
    for line in re.split(
        r"[\r\n]+|(?<=[。；;！？])|[，,](?=(?:未封存|封存|普通|未停放|停放).{0,10}\d+\s*[天日])",
        "".join(root.itertext()),
    ):
        quote = " ".join(line.split())
        if not quote or len(quote) > 160 or _PRIVATE.search(quote):
            continue
        facts = _facts(quote)
        if not facts or quote in source.quotes:
            continue
        source.quotes.append(quote)
        for field, value in facts.items():
            old = getattr(result, field)
            if not old:
                setattr(result, field, value)
            elif old != value:
                result.conflict = True
                if field.endswith("_days"):
                    setattr(result, field, min(old, value))
        if len(source.quotes) == 12:
            break
    if source.quotes:
        result.sources.append(source)


def read_official(site: Any) -> Official | None:
    """只读首页、首页中的帮助和两者明确引用的文档，最多六次 GET。"""
    from .statistics import homepage

    base = homepage(getattr(site, "url", ""))
    if (
        not base.startswith("https://")
        or not str(getattr(site, "cookie", "") or "").strip()
    ):
        return None
    result = Official()
    try:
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
            home = _get(client, base)
            if home is None:
                return None
            links = _links(home, base, base)
            faq = next((url for url, (kind, _) in links.items() if kind == 2), "")
            help_page = _get(client, faq) if faq else None
            if help_page is not None:
                links.update(_links(help_page, faq, base))
            notices = [url for url in links if links[url][0] == 0]
            latest = max(notices, key=lambda url: links[url][1], default="")
            budget = 4
            for url in sorted(links, key=lambda u: links[u][0]):
                kind, _ = links[url]
                if kind == 0 and url != latest:
                    continue
                if url == faq:
                    root = help_page
                elif budget:
                    budget -= 1
                    root = _get(client, url)
                else:
                    continue
                if root is not None:
                    _extract(root, Evidence(title=_TITLES[kind], url=url), result)
                elif kind <= 1:
                    # 站规或公告请求失败时，不让残缺的 FAQ 豁免覆盖已核验的规则。
                    return None
    except (OSError, ValueError, TypeError, RuntimeError, etree.LxmlError):
        return None
    if (
        result.normal_days
        or result.parked_days
        or result.zero_days
        or result.exempt_min_level
        or result.parked_exempt_min_level
    ):
        return result
    return None
