"""从站点规则原文中保守解析盒子与限速字段，拿不准的字段留空。"""

from __future__ import annotations

import re
from typing import Any

_SPEED_PATTERN = (
    r"(\d+(?:\.\d+)?)\s*"
    r"(MiB\s*/\s*s|MB\s*/\s*s|KiB\s*/\s*s|KB\s*/\s*s|GiB\s*/\s*s|GB\s*/\s*s|"
    r"MiBps|MBps|KiBps|KBps|GiBps|GBps|"
    r"M\s*/\s*s|K\s*/\s*s|G\s*/\s*s|Mbps|Gbps|Kbps)"
)
_SPEED = re.compile(_SPEED_PATTERN, re.IGNORECASE)
_USER_LIMIT = re.compile(
    r"单种(?:最大)?上传(?:速度|速率|限速)|"
    r"上传(?:速度|速率).{0,12}(?:不得超过|不能超过|超过|限制|限速|上限)|"
    r"上传限速|"
    r"限制(?:单种)?上传(?:速度|速率|限速)|"
    r"刷流限速|单种限速",
    re.IGNORECASE,
)
_NEGATIVE_LIMIT = re.compile(
    r"(?:无|没有|未设|不设|不限制|不限速|取消|关闭|无需).{0,8}"
    r"(?:上传|下载|刷流)?(?:速度|速率|限速)|"
    r"(?:上传|下载|刷流)(?:速度|速率|限速).{0,8}"
    r"(?:无限制|不限速|不限制|为空|未设置)",
    re.IGNORECASE,
)
_VIP_FREE = re.compile(
    r"VIP.{0,20}(?:无限制|不受限|不限速|不限制)|(?:无限制|不受限|不限速).{0,12}VIP",
    re.IGNORECASE,
)
_H72 = re.compile(r"(?:48|72)\s*(?:小时|h)", re.IGNORECASE)
_VOLUME = r"种子(?:体积|大小)"
_BOX_MULT = re.compile(
    r"盒子.{0,24}?(?:发种|上传计算|计算上传|上传).{0,12}?"
    r"(\d+|单|双)\s*倍上传|盒子发种.{0,12}?(\d+|单|双)\s*倍上传",
    re.IGNORECASE,
)
_HOME_MULT = re.compile(
    r"家宽.{0,24}?(?:发种|上传).{0,12}?(\d+|单|双)\s*倍上传|"
    r"家宽.{0,20}?(\d+|单|双)\s*倍上传",
    re.IGNORECASE,
)
_UPLOAD_LIMIT = re.compile(
    r"发种.{0,18}?(?:限速|上传速度|上传速率|上传限速).{0,12}?" + _SPEED_PATTERN,
    re.IGNORECASE,
)


def _number(value: float) -> str:
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def _speed(value: str, unit: str) -> str:
    compact = re.sub(r"\s+", "", unit)
    lower = compact.lower()
    # Mbps/Gbps/Kbps 为比特速率（区分大小写：MBps 仍按字节速率处理）。
    if lower in {"mbps", "gbps", "kbps"} and not (
        len(compact) == 4 and compact[1] == "B"
    ):
        factor = {"kbps": 1 / 8000, "mbps": 1 / 8, "gbps": 125}[lower]
        return f"{_number(float(value) * factor)} MB/s"
    units = {
        "mib/s": "MiB/s",
        "mibps": "MiB/s",
        "mb/s": "MB/s",
        "mbps": "MB/s",
        "kib/s": "KiB/s",
        "kibps": "KiB/s",
        "kb/s": "KB/s",
        "kbps": "KB/s",
        "gib/s": "GiB/s",
        "gibps": "GiB/s",
        "gb/s": "GB/s",
        "gbps": "GB/s",
        "m/s": "M/s",
        "k/s": "K/s",
        "g/s": "G/s",
    }
    return f"{value} {units.get(lower, 'M/s')}"


def _clauses(quote: str) -> list[str]:
    return [
        part.strip()
        for part in re.split(r"[；;。！？\n]|(?<=，)", quote)
        if part.strip()
    ]


def _mult(value: str) -> str:
    if value in ("单", "单倍"):
        return "单倍上传"
    if value in ("双", "双倍"):
        return "双倍上传"
    return f"{value}倍上传"


def _limit72(quotes: list[str]) -> str:
    volume_values: list[str] = []
    download_values: list[str] = []
    for quote in quotes:
        if not _H72.search(quote) and not re.search(_VOLUME, quote):
            continue
        if len(set(re.findall(r"(\d+)\s*倍", quote))) > 1:
            continue
        prefix = "48h内" if re.search(r"48\s*(?:小时|h)", quote, re.IGNORECASE) else ""
        match = re.search(
            rf"{_VOLUME}(?:的)?\s*(\d+)\s*倍|(\d+)\s*倍\s*{_VOLUME}", quote
        )
        if match:
            number = match.group(1) or match.group(2)
            value = f"{prefix}{number}倍种子体积限制"
            if value not in volume_values:
                volume_values.append(value)
            continue
        match = re.search(r"下载量(?:的)?\s*(\d+)\s*倍|(\d+)\s*倍\s*下载量", quote)
        if match:
            number = match.group(1) or match.group(2)
            value = f"{number}倍下载量限制"
            if value not in download_values:
                download_values.append(value)
            continue
        match = re.search(
            r"72\s*(?:小时|h).{0,60}?(\d+)\s*倍|(\d+)\s*倍.{0,30}?72\s*(?:小时|h)",
            quote,
            re.IGNORECASE,
        )
        if match:
            number = match.group(1) or match.group(2)
            value = f"{number}倍种子体积限制"
            if value not in volume_values:
                volume_values.append(value)
    if len(volume_values) == 1:
        return volume_values[0]
    if volume_values:
        return ""
    return download_values[0] if len(download_values) == 1 else ""


def parse_limit_quotes(quotes: list[str]) -> dict[str, Any]:
    """保守解析；多个冲突值或没有明确依据时对应字段返回空字符串。"""
    fields: dict[str, Any] = {
        "box": "",
        "user": "",
        "vip": "",
        "limit72h": "",
        "upload": "",
        "home": "",
        "box_upload": "",
        "note": "",
    }
    clean = [str(q).strip() for q in quotes if str(q).strip()]
    text = "\n".join(clean)
    if "白盒" in text:
        fields["box"] = "白盒"
    elif "黑盒" in text:
        fields["box"] = "黑盒"

    user_values: list[str] = []
    vip_values: list[str] = []
    upload_values: list[str] = []
    home_values: list[str] = []
    box_values: list[str] = []
    for quote in clean:
        matched_clause = False
        for clause in _clauses(quote):
            speeds = list(
                dict.fromkeys(
                    speed
                    for value, unit in _SPEED.findall(clause)
                    if (speed := _speed(value, unit))
                )
            )
            if (
                len(speeds) != 1
                or _NEGATIVE_LIMIT.search(clause)
                or not _USER_LIMIT.search(clause)
            ):
                continue
            matched_clause = True
            vip = bool(re.search(r"VIP", clause, re.IGNORECASE)) and not bool(
                re.search(r"非\s*VIP", clause, re.IGNORECASE)
            )
            values = vip_values if vip else user_values
            if speeds[0] not in values:
                values.append(speeds[0])
        quote_speeds = list(
            dict.fromkeys(
                speed
                for value, unit in _SPEED.findall(quote)
                if (speed := _speed(value, unit))
            )
        )
        if (
            not matched_clause
            and len(quote_speeds) == 1
            and not _NEGATIVE_LIMIT.search(quote)
            and _USER_LIMIT.search(quote)
        ):
            vip = bool(re.search(r"VIP", quote, re.IGNORECASE)) and not bool(
                re.search(r"非\s*VIP", quote, re.IGNORECASE)
            )
            values = vip_values if vip else user_values
            if quote_speeds[0] not in values:
                values.append(quote_speeds[0])
        if (
            not re.search(r"非\s*VIP", quote, re.IGNORECASE)
            and _VIP_FREE.search(quote)
            and "无限制" not in vip_values
        ):
            vip_values.append("无限制")
        upload_match = _UPLOAD_LIMIT.search(quote)
        if upload_match:
            value = _speed(upload_match.group(1), upload_match.group(2))
            if value not in upload_values:
                upload_values.append(value)
        home_match = _HOME_MULT.search(quote)
        if home_match:
            value = _mult(home_match.group(1) or home_match.group(2))
            if value not in home_values:
                home_values.append(value)
        box_match = _BOX_MULT.search(quote)
        if box_match:
            value = _mult(box_match.group(1) or box_match.group(2))
            if value not in box_values:
                box_values.append(value)

    fields["user"] = user_values[0] if len(user_values) == 1 else ""
    fields["vip"] = vip_values[0] if len(vip_values) == 1 else ""
    fields["limit72h"] = _limit72(clean)
    fields["upload"] = upload_values[0] if len(upload_values) == 1 else ""
    fields["home"] = home_values[0] if len(home_values) == 1 else ""
    fields["box_upload"] = box_values[0] if len(box_values) == 1 else ""
    return fields
