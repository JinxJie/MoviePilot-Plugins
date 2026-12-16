"""仅从站内公开的规则条款提取保号依据，不保存页面或判断账号状态。"""

import re
from collections.abc import Callable
from contextlib import ExitStack, closing
from contextvars import ContextVar
from enum import StrEnum
from typing import Any
from urllib.parse import parse_qs, unquote, urljoin, urlsplit, urlunsplit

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
    exempt_min_level: str = ""
    levels: list[str] = []
    zero_days: int | None = None
    action: str = ""
    browser_only: bool = False
    conflict: bool = False
    sources: list[Evidence] = []


class _Issue(StrEnum):
    NETWORK = "网络请求失败"
    LOGIN = "请核对登录状态"
    FORBIDDEN = "HTTP 403，访问被拒绝"
    MISSING = "HTTP 404，页面不存在"
    REDIRECT = "页面发生跳转"
    HTTP = "响应状态异常"
    PAGE = "页面无法解析"


_TITLES = ("保号公告", "站规", "FAQ", "用户等级")
_BAD_SITE = "站点缺少有效的 HTTPS 地址"
_NO_LOGIN = "缺少站点登录信息"
_NO_TERMS = "未识别到有效保号条款"
_READ_ERROR = "站规核验异常"
_READ_EXCEPTIONS = (OSError, ValueError, TypeError, RuntimeError, etree.LxmlError)
_SAFE_REASONS = frozenset(
    f"{title}读取失败（{issue}）" for title in ("首页", *_TITLES) for issue in _Issue
) | {_BAD_SITE, _NO_LOGIN, _NO_TERMS, _READ_ERROR}
_reason: ContextVar[str | None] = ContextVar("official_failure", default=None)


def safe_failure_reason(value: object) -> str:
    return value if isinstance(value, str) and value in _SAFE_REASONS else ""


def read_with_reason(
    site: Any,
    reader: Callable[..., Official | None],
    **kwargs: Any,
) -> tuple[Official | None, str]:
    """仍兼容原单参入口，只在本次核验期间捕获固定分类。"""
    token = _reason.set("")
    try:
        result = reader(site, **kwargs) if kwargs else reader(site)
        return result, safe_failure_reason(_reason.get()) if result is None else ""
    finally:
        _reason.reset(token)


def _fail(reason: str) -> None:
    if _reason.get() is not None:
        _reason.set(reason)


_PATH = re.compile(
    r"/(rules?|site_rules|faq|help|wiki|levels?|ranks?|userclasses|classes|"
    r"news|announcements?|notices?)(?:\.(?:php|html?)|/\d{1,10})?/?",
    re.IGNORECASE,
)
_DOC_PATH = re.compile(
    r"/(?:wiki|docs?|guide|manual|help|faq|rules?|pages)(?:/[^\\\s]{1,60}){0,4}/?",
    re.IGNORECASE,
)
_FORBIDDEN_DOC = re.compile(
    r"/(?:login|signin|logout|register|signup|search|user|users|profile|special|edit|history|recent|tags|forgot|reset)(?:/|$)",
    re.IGNORECASE,
)
_TOPIC_LABEL = re.compile(
    r"规则|規則|教程|保号|保號|保留|等级|等級|账号|帳號|指南|公告|rules?|guide",
    re.IGNORECASE,
)
_DOC_HOST_LABELS = frozenset({"wiki", "docs", "doc", "help", "guide", "manual"})
_TOPIC = re.compile(
    r"保[号號]|不活[跃躍]|非活[跃躍]|未登|[账帳帐][号號戶户].{0,6}(?:清理|保留|封禁|刪除|删除)|封存"
)
_PRIVATE = re.compile(
    r"@|https?://|www\.|\d{6}|[a-z0-9_-]{20}|cookie|token|passkey|密码|密碼|邮箱|用[户戶]名|昵称|欢迎|歡迎|您[好已的]|\b(?:uid|ip|username)\b|\d+\.\d+\.\d+\.\d+",
    re.IGNORECASE,
)


def _root_host(host: str) -> str:
    return host.removeprefix("www.")


def _same_site(host: str, base_host: str) -> bool:
    root = _root_host(base_host)
    return host == base_host or host == root or host.endswith("." + root)


def _allowed_host(host: str, base_host: str) -> bool:
    if _same_site(host, base_host):
        return True
    if not host or "." not in host or re.fullmatch(r"[\d.]+", host):
        return False
    if host == "localhost" or host.endswith((".local", ".internal", ".lan")):
        return False
    return host.split(".", 1)[0].lower() in _DOC_HOST_LABELS


def _is_doc_host(host: str, base_host: str) -> bool:
    return host != base_host and host.split(".", 1)[0].lower() in _DOC_HOST_LABELS


def _classify_doc(label: str) -> tuple[int, str, int]:
    """按链接文字判断文档类型与抓取优先级。"""
    text = re.sub(r"\s+", "", label)
    content = bool(
        re.search(
            r"发种|發種|上传|上傳|下载|下載|字幕|邀请|邀請|盒子|H&R|保种|保種|求种|发布|评论|积分|魔力|认领|claim|限速|做种",
            text,
            re.IGNORECASE,
        )
    )
    priority = 5 if content else 2
    if re.search(
        r"等级|等級|用户组|用戶組|user.?group|level|rank|class|升级|降级",
        text,
        re.IGNORECASE,
    ) and not re.search(r"规则|規則|rule", text, re.IGNORECASE):
        return 3, "", 5 if content else 1
    if re.search(
        r"规则|規則|rule|总则|總則|general|账号|帳號|保留|保号|保號|不活跃|不活躍|inactive|policy",
        text,
        re.IGNORECASE,
    ):
        if not content and re.search(
            r"账号|帳號|保留|保号|保號|不活跃|不活躍|总则|總則|general|account",
            text,
            re.IGNORECASE,
        ):
            priority = 1
        return 1, "", priority
    if re.search(
        r"常见问题|faq|帮助|幫助|指南|guide|wiki|文档|文檔|docs|教程|manual",
        text,
        re.IGNORECASE,
    ):
        return 2, "", min(priority, 2)
    return 2, "", 4


def _links(root: Any, page: str, base: str) -> dict[str, tuple[int, str, int, bool]]:
    """只接受同站或 wiki/docs 子域的已知文档路由，不透传标题、片段或任意参数。"""
    base_host = urlsplit(base).hostname or ""
    links: dict[str, tuple[int, str, int, bool]] = {}
    for anchor in root.xpath("//a[@href and not(@onclick) and not(@download)]"):
        href = anchor.get("href").strip()
        if not href or len(href) > 256 or re.search(r"[\s\\\x00-\x1f]", href):
            continue
        if re.search(r"%(?![0-9A-Fa-f]{2})", href):
            continue
        label = "".join(anchor.itertext()) + " " + anchor.get("title", "")
        try:
            url = urljoin(page, href).split("#", 1)[0]
            parts = urlsplit(url)
        except ValueError:
            continue
        if parts.scheme != "https" or parts.port not in (None, 443):
            continue
        if parts.username or parts.password:
            continue
        if re.search(r"%2[fF]|%5[cC]|%00", parts.path):
            continue
        host = parts.hostname or ""
        if not _allowed_host(host, base_host):
            continue
        # 站内跳转脚本只解开指向本站的相对地址。
        if parts.path.lower() == "/adredir.php":
            params = parse_qs(parts.query)
            target = (params.get("url") or [""])[0]
            if not target.startswith("/") or "\\" in target:
                continue
            url = urljoin(base, target).split("#", 1)[0]
            parts = urlsplit(url)
            if parts.scheme != "https" or (parts.hostname or "") != host:
                continue
        path = unquote(parts.path) or "/"
        if (
            not path.startswith("/")
            or "\\" in path
            or ".." in path.split("/")
            or re.search(r"[\s\x00-\x1f]", path)
        ):
            continue
        query = parts.query
        forum_topic = ""
        if query:
            if re.fullmatch(r"(?:id|newsid|faqid|cat|section)=\d{1,10}", query):
                pass
            elif re.fullmatch(
                r"action=viewtopic&topicid=\d{1,10}(?:&page=[A-Za-z0-9]+)?", query
            ) and _TOPIC_LABEL.search(label):
                forum_topic = re.search(r"topicid=(\d{1,10})", query)[1]
            else:
                continue
        host_doc = _is_doc_host(host, base_host)
        route = _PATH.fullmatch(path)
        if route:
            name = route[1].lower()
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
            info = (kind, date, 0, True)
        elif forum_topic and path.lower().endswith("/forums.php"):
            url = urlunsplit(
                (
                    parts.scheme,
                    parts.netloc,
                    parts.path,
                    f"action=viewtopic&topicid={forum_topic}",
                    "",
                )
            )
            info = (1, "", 2, False)
        elif (
            _DOC_PATH.fullmatch(path)
            or (host_doc and path == "/")
            or (
                host_doc
                and path.startswith("/")
                and len([s for s in path.split("/") if s]) <= 4
            )
        ):
            if _FORBIDDEN_DOC.search(path):
                continue
            kind, date, priority = _classify_doc(label)
            info = (kind, date, priority, False)
        else:
            continue
        old = links.get(url)
        if old is None or _rank(url, info) < _rank(url, old):
            links[url] = info
    return links


def _unwrap_templates(html: str) -> str:
    """展开 wiki.js 等前端组件放在 <template slot="contents"> 中的正文。"""
    root = etree.HTML(html)
    if root is None:
        return html
    changed = False
    for tpl in list(root.xpath("//template")):
        text = " ".join("".join(tpl.itertext()).split())
        if tpl.get("slot") != "contents" and not (
            len(text) >= 80
            and tpl.xpath(
                "./*[self::p or self::li or self::tr or self::h2 or self::h3]"
            )
        ):
            continue
        parent = tpl.getparent()
        if parent is None:
            continue
        index = parent.index(tpl)
        tail = tpl.tail
        for offset, child in enumerate(list(tpl)):
            parent.insert(index + offset, child)
        if tail:
            previous = tpl.getprevious()
            if previous is not None:
                previous.tail = (previous.tail or "") + tail
            else:
                parent.text = (parent.text or "") + tail
        parent.remove(tpl)
        changed = True
    return etree.tostring(root, encoding="unicode") if changed else html


def _get(client: RequestUtils, url: str) -> tuple[Any, _Issue | None]:
    from .retention_profile import _clean_root

    try:
        res = client.get_res(url=url, allow_redirects=False)
        if res is None:
            return None, _Issue.NETWORK
        if res.status_code == 403:
            return None, _Issue.FORBIDDEN
        if res.status_code == 404:
            return None, _Issue.MISSING
        if res.status_code == 401:
            return None, _Issue.LOGIN
        if 300 <= res.status_code < 400 or getattr(res, "url", url) != url:
            target = getattr(res, "headers", {}).get("Location", "")
            if re.search(
                r"(?:^|/)(?:login|signin)(?:\.php)?/?$",
                urlsplit(target).path,
                re.IGNORECASE,
            ):
                return None, _Issue.LOGIN
            return None, _Issue.REDIRECT
        if res.status_code != 200:
            return None, _Issue.HTTP
        mime = (
            getattr(res, "headers", {}).get("Content-Type", "text/html").split(";")[0]
        )
        if mime.strip().lower() not in ("text/html", "application/xhtml+xml"):
            return None, _Issue.PAGE
        html = RequestUtils.get_decoded_html_content(res)
        if not isinstance(html, str) or len(html) > 2_000_000:
            return None, _Issue.PAGE
        root = _clean_root(_unwrap_templates(html))
        if root is None:
            return None, _Issue.PAGE
        if root.xpath('//input[translate(@type,"PASSWORD","password")="password"]'):
            return None, _Issue.LOGIN
        for node in root.xpath("//head|//form|//noscript|//iframe|//footer|//textarea"):
            node.getparent().remove(node)
        return root, None
    except _READ_EXCEPTIONS as error:
        return None, _Issue.NETWORK if isinstance(error, OSError) else _Issue.PAGE


_LOGIN = r"登[录錄陆陸入]|访问本站|訪問本站"
_ABSENT = re.compile(
    rf"(?:未曾?|没有|沒有|不|无|無|非)\s*(?:再|曾经)?(?:{_LOGIN}|活[跃躍动動])"
)
_DAY = re.compile(r"(?<![\d.])([1-9]\d{0,3})\s*[天日]")
_PARK = re.compile(r"封存|停放|停泊|挂起|掛起|休眠|parked", re.IGNORECASE)
_LEVEL = r"(?:[A-Za-z][A-Za-z-]{0,14}(?: [A-Za-z][A-Za-z-]{0,14}){0,2}|[\u4e00-\u9fff]{2,10}?)"
_THRESHOLD = re.compile(
    rf"(?:等级为|等级达到|等级|达到)?({_LEVEL})\s*(?:[（(][\u4e00-\u9fff]{{1,8}}[）)])?\s*"
    r"(?:及其以上|及以上|或以上|或更高|及更高|以上)"
)
_THRESHOLD_ALIAS = re.compile(
    rf"[\u4e00-\u9fff]{{2,10}}\s*[（(]({_LEVEL})[）)]\s*(?:及其以上|及以上|或以上|或更高|及更高|以上)"
)
_EXEMPT = re.compile(
    r"永[远久](?:性)?(?:保留|有效|免|不)|永久(?:性)?(?:保留|有效|免|不)|永不(?:被)?(?:删除|封禁|清理)"
    r"|不(?:会|會)(?:被)?(?:删除|封禁|清理)|免(?:除)?登[录錄陆陸入]|无[需须]登[录錄陆陸入]"
)
_ACTION = re.compile(r"封禁|禁用|封号|删除|清理|禁封|停用|冻结|注销")
_ORDER = re.compile(
    r"等级(?:顺序|排序|列表)?\s*[：:]?\s*[（(]?(?:由|从)?低(?:到|至|→)高[）)]?\s*[：:]?\s*(.+)"
)
_TRAD = str.maketrans(
    "戶帳號刪長瀏覽註冊無傳載為級從順凍結會僅須連續經過錄陸",
    "户账号删长浏览注册无传载为级从顺冻结会仅须连续经过录陆",
)
_LEVEL_STOP = frozenset(
    {"规则", "限制", "条件", "标准", "要求", "用户", "账号", "等级", "会员"}
)


def _valid_level(value: str) -> str:
    """排除「不受以上规则限制」这类被误识别成等级阈值的短语。"""
    level = value.strip()
    if (
        not level
        or re.search(r"[不无未免]", level)
        or level.endswith(("以上", "以下"))
        or level in _LEVEL_STOP
    ):
        return ""
    return level


def _threshold_level(text: str) -> str:
    match = _THRESHOLD.search(text) or _THRESHOLD_ALIAS.search(text)
    return _valid_level(match[1]) if match else ""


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
        r"不予|不被|免于|并非|取消|不再|例如|举例|不适用|不代表|不保证|不一定|并不|不需要|无需使用|不必"
        r"|被封禁的|被封禁用户|封禁的|封禁用户|解封|种子|做种|考核|分享率|邀请|日志保留",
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
    # 只识别保留账号等级，封存相关条款不参与保号判定。
    if parked:
        return {}
    if _EXEMPT.search(text):
        level = _threshold_level(text)
        if level:
            facts["exempt_min_level"] = level
            return facts
    days = [int(d) for d in _DAY.findall(text) if int(d) <= 3650]
    if not days or re.search(
        r"不会|不封禁|不删除|不清理|不禁用|永不|不作|永久保留", text
    ):
        return facts
    action = _ACTION.search(text)
    zero_flow = re.search(
        r"(?:没有|沒有|无|無)(?:任何)?\s*流量|流量.{0,6}[0零]|上传.{0,6}下载.{0,6}[0零]",
        text,
    )
    if zero_flow and action:
        facts["zero_days"] = min(days)
    elif (
        not re.search(r"注册|流量|新手", text)
        and len(days) == 1
        and (
            (_ABSENT.search(text) and action)
            or re.search(
                r"(?:每|至少|必须|须|需).{0,8}[天日].{0,12}登[录陆入].{0,6}(?:一|1)次",
                text,
            )
        )
    ):
        facts["normal_days"] = days[0]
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
                same = False
                if isinstance(old, str) and isinstance(value, str):
                    left, right = old.casefold().split(), value.casefold().split()
                    shorter, longer = (
                        (left, right) if len(left) <= len(right) else (right, left)
                    )
                    same = old.casefold() == value.casefold() or (
                        field.endswith("_min_level")
                        and bool(shorter)
                        and longer[: len(shorter)] == shorter
                    )
                # 等级名大小写、处置措辞与不同人群的零流量期限不视为条款冲突。
                if not same and field not in ("action", "zero_days"):
                    result.conflict = True
                if field.endswith("_days"):
                    setattr(result, field, min(old, value))
        if len(source.quotes) == 12:
            break
    if source.quotes:
        result.sources.append(source)


def _rank(url: str, info: tuple[int, str, int, bool]) -> tuple[int, int, int, str]:
    return (info[2], info[0], len(urlsplit(url).path), url)


def _crawl(url: str, kind: int, base_host: str) -> bool:
    host = urlsplit(url).hostname or ""
    return kind in (2, 3) or _is_doc_host(host, base_host)


def _has_terms(result: Official) -> bool:
    return bool(result.normal_days or result.zero_days or result.exempt_min_level)


def read_official(
    site: Any,
    rules_url: str = "",
    userid: str = "",
    username: str = "",
) -> Official | None:
    """只读首页、明确链接文档与可选模板页，最多六次 GET。"""
    from .site_routes import expand_template
    from .statistics import homepage

    base = homepage(getattr(site, "url", ""))
    if not base.startswith("https://"):
        _fail(_BAD_SITE)
        return None
    if not str(getattr(site, "cookie", "") or "").strip():
        _fail(_NO_LOGIN)
        return None
    result = Official()
    reason = _NO_TERMS
    base_host = urlsplit(base).hostname or ""
    ua = site.ua or settings.SITE_USER_AGENT
    proxies = settings.PROXY if site.proxy else None
    try:
        with ExitStack() as stack:
            client = stack.enter_context(
                closing(
                    RequestUtils(
                        cookies=site.cookie,
                        ua=ua,
                        proxies=proxies,
                        timeout=6,
                        verify=True,
                        accept_type="text/html",
                    )
                )
            )
            anon: Any = None

            def client_for(url: str) -> Any:
                nonlocal anon
                host = urlsplit(url).hostname or ""
                if _same_site(host, base_host):
                    return client
                if anon is None:
                    anon = stack.enter_context(
                        closing(
                            RequestUtils(
                                cookies=None,
                                ua=ua,
                                proxies=proxies,
                                timeout=6,
                                verify=True,
                                accept_type="text/html",
                            )
                        )
                    )
                return anon

            template_url = (
                expand_template(
                    rules_url,
                    base,
                    userid=userid,
                    username=username,
                    purpose="rules",
                )
                if rules_url
                else ""
            )
            if template_url:
                template_root, _template_issue = _get(
                    client_for(template_url), template_url
                )
                if template_root is not None:
                    _extract(
                        template_root,
                        Evidence(title="站规", url=template_url),
                        result,
                    )
            home, issue = _get(client, base)
            if issue:
                if _has_terms(result):
                    return result
                _fail(f"首页读取失败（{issue}）")
                return None
            links = _links(home, base, base)
            faq = next(
                (
                    url
                    for url in sorted(links, key=lambda u: _rank(u, links[u]))
                    if links[url][0] == 2
                ),
                "",
            )
            roots: dict[str, tuple[Any, _Issue | None]] = {}
            if faq:
                roots[faq] = _get(client_for(faq), faq)
                if roots[faq][0] is not None:
                    for url, info in _links(roots[faq][0], faq, base).items():
                        old = links.get(url)
                        if old is None or _rank(url, info) < _rank(url, old):
                            links[url] = info
            notices = [url for url in links if links[url][0] == 0]
            latest = max(notices, key=lambda url: links[url][1], default="")
            budget = max(0, 4 - (1 if template_url else 0))
            done: set[str] = set()
            while True:
                pending = [
                    url
                    for url in links
                    if url not in done and (links[url][0] != 0 or url == latest)
                ]
                if not pending:
                    break
                url = min(pending, key=lambda u: _rank(u, links[u]))
                if url == template_url:
                    continue
                kind, _, _, primary = links[url]
                if url in roots:
                    root, issue = roots[url]
                elif budget:
                    budget -= 1
                    root, issue = _get(client_for(url), url)
                    roots[url] = (root, issue)
                else:
                    done.add(url)
                    continue
                done.add(url)
                if issue is None:
                    _extract(root, Evidence(title=_TITLES[kind], url=url), result)
                    if _crawl(url, kind, base_host):
                        for found, info in _links(root, url, base).items():
                            old = links.get(found)
                            if old is None or _rank(found, info) < _rank(found, old):
                                links[found] = info
                elif primary and kind <= 1:
                    # 站规或公告请求失败时，不让残缺的 FAQ 豁免覆盖已核验的规则。
                    _fail(f"{_TITLES[kind]}读取失败（{issue}）")
                    return None
                elif reason == _NO_TERMS:
                    reason = f"{_TITLES[kind]}读取失败（{issue}）"
    except _READ_EXCEPTIONS:
        _fail(_READ_ERROR)
        return None
    if result.normal_days or result.zero_days or result.exempt_min_level:
        return result
    _fail(reason)
    return None
