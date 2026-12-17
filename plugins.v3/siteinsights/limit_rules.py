"""从站点规则原文中保守解析盒子与限速字段，拿不准的字段留空。"""

from __future__ import annotations

import re
from typing import Any

_SPEED = re.compile(
    r"(\d+(?:\.\d+)?)\s*(MiB\s*/\s*s|MB\s*/\s*S|M\s*/\s*s)", re.IGNORECASE
)
_UNITS = {"mib/s": "MiB/s", "mb/s": "MB/s", "m/s": "M/s"}
_USER_LIMIT = re.compile(
    r"单种(?:最大)?上传速度|上传速度.{0,12}(?:不得超过|不能超过|超过|限制|限速)|"
    r"刷流限速|单种限速",
    re.IGNORECASE,
)
_VIP_FREE = re.compile(
    r"VIP.{0,20}(?:无限制|不受限|不限速|不限制)|(?:无限制|不受限|不限速).{0,12}VIP",
    re.IGNORECASE,
)
_H72 = re.compile(r"(?:48|72)\s*(?:小时|h)", re.IGNORECASE)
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
    r"发种.{0,18}?(?:限速|上传速度).{0,12}?(\d+(?:\.\d+)?)\s*"
    r"(MiB\s*/\s*s|MB\s*/\s*S|M\s*/\s*s)",
    re.IGNORECASE,
)


def _speed(value: str, unit: str) -> str:
    canonical = _UNITS.get(re.sub(r"\s+", "", unit).lower(), "M/s")
    return f"{value} {canonical}"


def _mult(value: str) -> str:
    if value in ("单", "单倍"):
        return "单倍上传"
    if value in ("双", "双倍"):
        return "双倍上传"
    return f"{value}倍上传"


def _limit72(quotes: list[str]) -> str:
    values: list[str] = []
    for quote in quotes:
        if not _H72.search(quote) and "种子体积" not in quote and "下载量" not in quote:
            continue
        if len(set(re.findall(r"(\d+)\s*倍", quote))) > 1:
            continue
        match = re.search(r"种子体积(?:的)?\s*(\d+)\s*倍|(\d+)\s*倍\s*种子体积", quote)
        if match:
            number = match.group(1) or match.group(2)
            prefix = (
                "48h内" if re.search(r"48\s*(?:小时|h)", quote, re.IGNORECASE) else ""
            )
            value = f"{prefix}{number}倍种子体积限制"
            if value not in values:
                values.append(value)
            continue
        match = re.search(r"下载量(?:的)?\s*(\d+)\s*倍|(\d+)\s*倍\s*下载量", quote)
        if match:
            number = match.group(1) or match.group(2)
            value = f"{number}倍下载量限制"
            if value not in values:
                values.append(value)
            continue
        match = re.search(
            r"72\s*(?:小时|h).{0,60}?(\d+)\s*倍|(\d+)\s*倍.{0,30}?72\s*(?:小时|h)",
            quote,
            re.IGNORECASE,
        )
        if match:
            number = match.group(1) or match.group(2)
            value = f"{number}倍种子体积限制"
            if value not in values:
                values.append(value)
    return values[0] if len(values) == 1 else ""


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
        matches = _SPEED.findall(quote)
        units = [unit for _, unit in matches]
        speeds = [value for value, _ in matches]
        if len(set(speeds)) > 1:
            speeds, units = [], []
        if speeds and _USER_LIMIT.search(quote):
            if re.search(r"VIP", quote, re.IGNORECASE) and not re.search(
                r"非\s*VIP", quote, re.IGNORECASE
            ):
                value = _speed(speeds[0], units[0])
                if value not in vip_values:
                    vip_values.append(value)
            else:
                value = _speed(speeds[0], units[0])
                if value not in user_values:
                    user_values.append(value)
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
