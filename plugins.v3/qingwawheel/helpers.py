"""Strict response accounting and an injectable SDK site credential boundary."""

import math
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

BATCH_OPTIONS = {5: "0", 10: "1"}
RULES = {
    "vip_conversion_bonus": 250000,
    "badge_conversion_bonus": 100000,
    "rename_stacks": False,
    "rainbow_stacks": True,
}


class AccountingError(ValueError):
    """A paid result cannot be completely accounted for."""


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1
        elif tag in ("br", "p", "div", "li") and not self.hidden:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)
        elif tag in ("p", "div", "li") and not self.hidden:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain_text(value, limit=8000):
    if not isinstance(value, str):
        raise AccountingError("结果文本缺失")
    parser = _Text()
    parser.feed(value)
    text = "".join(parser.parts)
    text = re.sub(r"(?i)\b(cookie|authorization|token|password)\s*[:=]\s*[^\s,;]+", r"\1=[redacted]", text)
    return text.strip()[:limit]


def number(value, default=0):
    if isinstance(value, bool):
        return default
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except TypeError, ValueError, OverflowError:
        return default


def parse_page(html):
    text = plain_text(html, limit=None)
    amounts = []
    for pattern in (r"当前用户拥有蝌蚪\s*[：:]\s*([\d,]+(?:\.\d+)?)", r"每次抽奖需要蝌蚪\s*[：:]\s*([\d,]+(?:\.\d+)?)"):
        match = re.search(pattern, text)
        if not match:
            raise AccountingError("未找到登录后的蝌蚪余额或单抽费用")
        value = number(match.group(1).replace(",", ""), -1)
        if value < 0:
            raise AccountingError("余额或费用无效")
        amounts.append(value)
    if amounts[1] <= 0:
        raise AccountingError("单抽费用无效")
    return tuple(amounts)


def _prize(line):
    line = re.sub(r"^(?:恭喜(?:您|你)?(?:获得|抽中)?|获得|抽中)\s*[：:]?\s*", "", line).strip(" ！!。")
    amount = r"([\d,]+(?:\.\d+)?)"
    # Exact money-only rewards. Numbers in durations and invitations are never money.
    match = re.fullmatch(r"(?:蝌蚪\s*(?:[×xX*：:]\s*)?" + amount + r"|" + amount + r"\s*(?:点)?蝌蚪)", line)
    if match:
        value = number((match.group(1) or match.group(2)).replace(",", ""), -1)
        if value < 0:
            raise AccountingError("蝌蚪奖品金额无效")
        return f"蝌蚪 {value:g}", "beans", value, value
    if re.fullmatch(r"(?:谢谢参与|再接再厉|未中奖|没有中奖)", line):
        return line, "none", 0, 0
    # Only a complete actual result can establish a conversion; never infer it from account status.
    conversion = re.fullmatch(
        r"(VIP(?:\s*7\s*(?:天|Day\(s\)))?|徽章(?:\s*冬\s*[（(]动态[）)])?)"
        r"(?:奖励)?\s*(?:已)?(?:折算|转换|兑换|折合|转为)\s*(?:为|成)?\s*"
        r"(?:([\d,]+)\s*(?:点)?蝌蚪|蝌蚪\s*([\d,]+))",
        line,
        flags=re.IGNORECASE,
    )
    if conversion:
        kind = "vip" if conversion.group(1).upper().startswith("VIP") else "badge"
        value = number((conversion.group(2) or conversion.group(3)).replace(",", ""), -1)
        if value != RULES[kind + "_conversion_bonus"]:
            raise AccountingError("奖品实际转换金额与站点规则不一致")
        return line, kind, value, value
    badge = re.fullmatch(r"徽章\s*冬\s*[（(]动态[）)]", line)
    if badge:
        return line, "badge", 1, 0
    # 上传量：数值只是流量，不计入蝌蚪收益。
    upload = re.fullmatch(r"上传量?\s*" + amount + r"\s*(GB|TB|MB)", line, flags=re.IGNORECASE)
    if upload:
        return line, "upload", number(upload.group(1).replace(",", ""), 0), 0
    # 补签卡：站点文本形如「补签卡 1」，尾部数字是张数。
    makeup = re.fullmatch(r"(?:补签卡)(?:\s*[×xX*]?\s*(\d+)\s*(?:张|个)?)?", line)
    if makeup:
        return line, "makeup", int(makeup.group(1) or 1), 0
    # 彩虹 ID / 改名卡：可能带时长或张数，都不折算蝌蚪。
    if re.fullmatch(r"彩虹\s*(?:ID|id|卡)(?:\s*[×xX*]?\s*\d+\s*(?:天|日|张|个|次|Day\(s\)|Days?))?", line):
        return line, "rainbow", 1, 0
    if re.fullmatch(r"(?:改名(?:卡)?)(?:\s*[×xX*]?\s*\d+\s*(?:天|日|张|个|次)?)?", line):
        return line, "rename_card", 1, 0
    for pattern, kind in (
        (r"(?:VIP|vip)(?:\s*[×xX*]?\s*\d+\s*(?:天|日|个月|月|Day\(s\)|Days?))?", "vip"),
        (r"(?:\d+\s*(?:天|日|个月|月|Day\(s\)|Days?)\s*)?(?:VIP|vip)", "vip"),
        (r"(?:邀请(?:卡|名额)?)(?:\s*[×xX*]?\s*\d+\s*(?:张|个|枚)?)?", "invite"),
    ):
        if re.fullmatch(pattern, line, flags=re.IGNORECASE):
            unit = re.search(r"\d+", line)
            return line, kind, int(unit.group()) if unit else 1, 0
    raise AccountingError("奖品含义无法完整确认")


def parse_prizes(raw, expected):
    """Only accept individually identified rewards or explicit aggregate hit counts."""
    lines = [line.strip() for line in plain_text(raw).splitlines() if line.strip()]
    prizes: dict[str, dict] = {}
    count = earned = wins = 0
    for line in lines:
        hits = 1
        # Multiplicity is unambiguous only with an explicit occurrence unit.
        match = re.fullmatch(r"(.+?)\s*[×xX*]\s*(\d+)\s*(?:次|份)", line)
        if match:
            line, hits = match.group(1), int(match.group(2))
        else:
            # Accept explicit occurrence counts; durations and card quantities stay part of the prize.
            prefix = re.fullmatch(r"(\d+)\s*次\s*(.+)", line)
            if prefix:
                hits, line = int(prefix.group(1)), prefix.group(2)
        if hits <= 0:
            raise AccountingError("奖品次数无效")
        name, kind, value, money = _prize(line)
        # This site's monetary aggregation has not been verified with a paid draw.
        # The shared site engine can collapse unlike amounts under one label.
        if hits > 1 and money:
            raise AccountingError("货币聚合次数不能证明逐抽实际金额，请核对原站点结果")
        entry = prizes.setdefault(name, {"type": kind, "count": 0, "total": 0, "value": value})
        entry["count"] += hits
        entry["total"] += value * hits
        count += hits
        earned += money * hits
        wins += hits if kind != "none" else 0
    if count != expected:
        raise AccountingError("批量返回奖品次数与提交抽数不一致")
    return {"count": count, "earned": earned, "wins": wins, "prizes": prizes}


def _configured_site(domain):
    """Lazy canonical V3 site accessor; never import the legacy compatibility path."""
    from app.db.oper.site import SiteOper

    site = SiteOper().get_by_domain(domain)
    if site is None:
        return None
    configured = str(site.domain or "").strip()
    host = urlsplit(configured if "://" in configured else "https://" + configured).hostname
    if host not in (domain, "www." + domain):
        raise RuntimeError("站点管理返回的域名与 qingwapt.com 不匹配")
    return {"cookie": site.cookie, "ua": site.ua, "proxy": site.proxy}


def normalize_cookie(raw) -> str:
    """规范化手动填写的 Cookie：接受整段请求头、多行与尾部分号。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    text = re.sub(r"(?i)^\s*cookie\s*:\s*", "", text)
    text = re.sub(r"\s*(?:\r?\n)+\s*", "; ", text)
    text = text.replace("\t", " ")
    text = re.sub(r";\s*;+", ";", text)
    return text.strip().strip(";").strip()


def load_site_credentials(site_service=None, cookie_source="site", manual_cookie=""):
    """按配置来源解析凭据：手动填写优先，其次 MoviePilot 站点管理。"""
    if str(cookie_source or "").strip().lower() == "manual":
        cookie = normalize_cookie(manual_cookie)
        if not cookie:
            raise RuntimeError("请填写 qingwapt.com Cookie，或改用站点管理读取")
        return {"cookie": cookie, "ua": "", "proxy": False}
    site = (site_service or _configured_site)("qingwapt.com")
    if not isinstance(site, dict) or not str(site.get("cookie") or "").strip():
        raise RuntimeError("请在 MoviePilot 站点管理配置 qingwapt.com Cookie")
    return {"cookie": str(site["cookie"]), "ua": str(site.get("ua") or ""), "proxy": bool(site.get("proxy", False))}
