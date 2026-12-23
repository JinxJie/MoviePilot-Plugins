"""内置站点等级与保号规则预设（规则页需登录或为自定义解析的站点）。"""

from __future__ import annotations

from typing import Any

_GIB = 1024**3
_TIB = 1024**4


def _level(name: str, **extra: Any) -> dict[str, Any]:
    return {"name": name, **extra}


def _weeks(days: int) -> float:
    return round(days / 7, 2)


_BUTTERFLY_PRESET: dict[str, Any] = {
    "source_title": "站点等级规则",
    "source_url": "https://hudbt.hust.edu.cn/",
    "levels": [
        _level("User", requirement="新用户默认等级。"),
        _level(
            "易形(Power User)",
            weeks=4,
            download=50 * _GIB,
            ratio=1.05,
            downgrade_ratio=0.95,
            privileges=[
                "得到一个邀请名额",
                "可以直接发布种子",
                "可以查看 NFO 文档与用户列表",
            ],
        ),
        _level(
            "化蛹(Elite User)",
            weeks=9,
            download=120 * _GIB,
            ratio=1.55,
            downgrade_ratio=1.45,
            privileges=["封存账号后不会被删除"],
        ),
        _level(
            "破茧(Crazy User)",
            weeks=16,
            download=300 * _GIB,
            ratio=2.05,
            downgrade_ratio=1.95,
            privileges=["得到一个邀请名额", "可以在做种/下载/发布时选择匿名模式"],
        ),
        _level(
            "恋风(Insane User)",
            weeks=25,
            download=500 * _GIB,
            ratio=2.55,
            downgrade_ratio=2.45,
            privileges=["可以查看普通日志"],
        ),
        _level(
            "翩跹(Veteran User)",
            weeks=36,
            download=750 * _GIB,
            ratio=3.05,
            downgrade_ratio=2.95,
            privileges=[
                "得到一个邀请名额",
                "可以查看其它用户的评论、帖子历史",
                "永远保留账号",
            ],
        ),
        _level(
            "归尘(Extreme User)",
            weeks=49,
            download=_TIB,
            ratio=3.55,
            downgrade_ratio=3.45,
            privileges=["可以更新过期的外部信息", "可以查看 Extreme User 论坛"],
        ),
        _level(
            "幻梦(Ultimate User)",
            weeks=64,
            download=1.5 * _TIB,
            ratio=4.05,
            downgrade_ratio=3.95,
        ),
        _level(
            "逍遥(Nexus Master)",
            weeks=81,
            download=3 * _TIB,
            ratio=4.55,
            downgrade_ratio=4.45,
        ),
    ],
}

_STAGEABOVE_PRESET: dict[str, Any] = {
    "source_title": "站点等级与权限规则",
    "source_url": "https://www.stageabove.top/rules",
    "levels": [
        _level(
            "Peasant",
            requirement="分享率触发布衣降级条件时降为布衣（Lv.0）；需改善分享率以恢复。",
            privileges=["下载与部分互动权限受限。"],
        ),
        _level(
            "User",
            requirement="注册即获得（初始等级）；分享率低于 1 会按布衣规则处理。",
            privileges=["基础浏览、下载、求种、候选、评论与集市权限。"],
        ),
        _level(
            "Power User",
            weeks=4,
            seed_points=40000,
            download=50 * _GIB,
            ratio=1.05,
            downgrade_ratio=0.95,
            requirement="注册满 4 周；累计做种积分 ≥ 40,000；下载量 ≥ 50 GB；分享率 ≥ 1.05。",
            privileges=["可发布种子。", "首次升级奖励：永久邀请 ×1。"],
        ),
        _level(
            "Elite User",
            weeks=8,
            seed_points=80000,
            download=120 * _GIB,
            ratio=1.55,
            downgrade_ratio=1.45,
            requirement="注册满 8 周；累计做种积分 ≥ 80,000；下载量 ≥ 120 GB；分享率 ≥ 1.55。",
        ),
        _level(
            "Crazy User",
            weeks=15,
            seed_points=150000,
            download=300 * _GIB,
            ratio=2.05,
            downgrade_ratio=1.95,
            requirement="注册满 15 周；累计做种积分 ≥ 150,000；下载量 ≥ 300 GB；分享率 ≥ 2.05。",
            privileges=["首次升级奖励：永久邀请 ×2。"],
        ),
        _level(
            "Insane User",
            weeks=25,
            seed_points=250000,
            download=500 * _GIB,
            ratio=2.55,
            downgrade_ratio=2.45,
            requirement="注册满 25 周；累计做种积分 ≥ 250,000；下载量 ≥ 500 GB；分享率 ≥ 2.55。",
        ),
        _level(
            "Veteran User",
            weeks=40,
            seed_points=400000,
            download=750 * _GIB,
            ratio=3.05,
            downgrade_ratio=2.95,
            requirement="注册满 40 周；累计做种积分 ≥ 400,000；下载量 ≥ 750 GB；分享率 ≥ 3.05。",
            privileges=["首次升级奖励：永久邀请 ×3。"],
        ),
        _level(
            "Extreme User",
            weeks=60,
            seed_points=600000,
            download=1024 * _GIB,
            ratio=3.55,
            downgrade_ratio=3.45,
            requirement="注册满 60 周；累计做种积分 ≥ 600,000；下载量 ≥ 1024 GB；分享率 ≥ 3.55。",
        ),
        _level(
            "Ultimate User",
            weeks=80,
            seed_points=800000,
            download=1536 * _GIB,
            ratio=4.05,
            downgrade_ratio=3.95,
            requirement="注册满 80 周；累计做种积分 ≥ 800,000；下载量 ≥ 1536 GB；分享率 ≥ 4.05。",
            privileges=["首次升级奖励：永久邀请 ×5。"],
        ),
        _level(
            "Stage Master",
            weeks=100,
            seed_points=1000000,
            download=3072 * _GIB,
            ratio=4.55,
            downgrade_ratio=4.45,
            requirement="注册满 100 周；累计做种积分 ≥ 1,000,000；下载量 ≥ 3072 GB；分享率 ≥ 4.55。",
            privileges=["首次升级奖励：永久邀请 ×10。", "永久保号。"],
        ),
        _level(
            "VIP",
            requirement="特殊等级，不参与自动升级，按站点安排调整。",
            privileges=["可使用资源界面、发送邀请与进入成人区。", "封存后永久保号。"],
        ),
        _level(
            "Retiree",
            requirement="特殊等级，不参与自动升级，按站点安排调整。",
        ),
        _level(
            "Uploader",
            requirement="特殊等级，不参与自动升级，按站点安排调整。",
            privileges=["可发布官方区域，并设置促销、H&R、置顶与匿名发布。"],
        ),
        _level(
            "Team Leader",
            requirement="特殊等级，不参与自动升级，按站点安排调整。",
        ),
        _level(
            "Moderator",
            requirement="特殊等级，不参与自动升级，按站点安排调整。",
            privileges=["可使用站点目录与内容管理权限。"],
        ),
        _level(
            "Administrator",
            requirement="特殊等级，不参与自动升级，按站点安排调整。",
            privileges=["可访问管理面板并管理种子、内容与邀请。"],
        ),
        _level(
            "Sysop",
            requirement="特殊等级，不参与自动升级，按站点安排调整。",
            privileges=["可管理用户与站点运维。"],
        ),
        _level(
            "Staff Leader",
            requirement="特殊等级，不参与自动升级，按站点安排调整。",
            privileges=["拥有站点管理与设置权限。"],
        ),
    ],
}

PRESETS: dict[str, dict[str, Any]] = {
    "colapt.com": {
        "source_title": "站点等级与考核规则",
        "source_url": "https://www.colapt.com/wiki",
        "levels": [
            _level(
                "迷你罐",
                requirement="注册即是；未登录 60 天停用账号；分享率低于 0.8 降为迷你罐。",
                privileges=[
                    "基础权限；可在「我的等级」查看当前等级、升级缺口与升级价格。",
                    "分享率低于 1.0 连续 3 天警告，持续低于 0.5 可能停用账号。",
                ],
            ),
            _level(
                "经典罐",
                weeks=1,
                upload=50 * _GIB,
                ratio=1.0,
                snatches=5,
                downgrade_ratio=0.8,
                requirement="升级价格 22,000 瓶盖 + 35 可乐；未登录 45 天降级。",
                privileges=["达到门槛后需支付瓶盖与核子可乐解锁；保级分享率 0.8。"],
            ),
            _level(
                "玻璃瓶",
                weeks=round(30 / 7, 2),
                upload=200 * _GIB,
                ratio=1.2,
                snatches=20,
                downgrade_ratio=0.96,
                requirement="升级价格 93,000 瓶盖 + 115 可乐；未登录 60 天降级。",
                privileges=["达到门槛后需支付瓶盖与核子可乐解锁；保级分享率 0.96。"],
            ),
            _level(
                "分享装",
                weeks=round(90 / 7, 2),
                upload=_TIB,
                ratio=1.5,
                snatches=50,
                downgrade_ratio=1.2,
                requirement="升级价格 272,000 瓶盖 + 300 可乐；未登录 90 天降级。",
                privileges=["达到门槛后需支付瓶盖与核子可乐解锁；保级分享率 1.2。"],
            ),
            _level(
                "家庭装",
                weeks=round(180 / 7, 2),
                upload=5 * _TIB,
                ratio=2.0,
                snatches=100,
                downgrade_ratio=1.6,
                requirement="升级价格 433,000 瓶盖 + 450 可乐；未登录 120 天降级。",
                privileges=["达到门槛后需支付瓶盖与核子可乐解锁；保级分享率 1.6。"],
            ),
            _level(
                "可乐收藏家",
                weeks=round(365 / 7, 2),
                upload=20 * _TIB,
                ratio=2.5,
                snatches=300,
                downgrade_ratio=2.0,
                requirement="升级价格 923,000 瓶盖 + 1,925 可乐；未登录 180 天降级。",
                privileges=["达到门槛后需支付瓶盖与核子可乐解锁；保级分享率 2.0。"],
            ),
            _level(
                "可乐大亨",
                weeks=round(730 / 7, 2),
                upload=50 * _TIB,
                ratio=3.0,
                snatches=1000,
                downgrade_ratio=2.4,
                is_kept=True,
                requirement="升级价格 2,865,000 瓶盖 + 3,825 可乐；保号，不因长期未登录降级。",
                privileges=["最高等级；保号不降级；保级分享率 2.4。"],
            ),
        ],
        "official": {
            "normal_days": 60,
            "exempt_min_level": "可乐大亨",
            "exempt_levels": ["可乐大亨"],
            "action": "降级或停用",
            "sources": [
                {
                    "title": "站点等级与考核规则",
                    "url": "https://www.colapt.com/wiki",
                    "quotes": [
                        "本站共有 7 个等级，从低到高：迷你罐 → 经典罐 → 玻璃瓶 → 分享装 → 家庭装 → 可乐收藏家 → 可乐大亨。",
                        "在当前等级连续未活跃满上面列出的天数，就降一级，并失去该级的解锁；在最低一级（迷你罐）满 60 天未活跃，账号会被停用。",
                        "可乐大亨保号，不会因为长期未登录降级。",
                        "只统计网页活跃：用浏览器登录或使用本站网页都算；API Key、RSS / 订阅、做种客户端都不算。",
                        "未登录降级：迷你罐 60 天停用；经典罐 45 天；玻璃瓶 60 天；分享装 90 天；家庭装 120 天；可乐收藏家 180 天。",
                    ],
                }
            ],
        },
    },
    "m-team.cc": {
        "source_title": "M-Team Wiki · 帳號相關",
        "source_url": "https://wiki.m-team.cc/zh-tw/account-rules",
        "levels": [
            _level(
                "乞丐(Peasant)",
                requirement="分享率过低时自动降级；5 天警告期内未改善将被禁用并删除账号。",
                privileges=["连接数与下载权限受限。"],
            ),
            _level(
                "小卒(User)",
                requirement="新用户默认级别。",
                privileges=["可以發候選、發佈趣味盒、兌換魔力。"],
            ),
            _level(
                "捕頭(Power User)",
                weeks=4,
                download=200 * _GIB,
                ratio=2,
                downgrade_ratio=1.9,
                privileges=["同小卒(User)。"],
            ),
            _level(
                "知縣(Elite User)",
                weeks=8,
                download=400 * _GIB,
                ratio=3,
                downgrade_ratio=2.9,
                privileges=["可以發送邀請。"],
            ),
            _level(
                "通判(Crazy User)",
                weeks=12,
                download=500 * _GIB,
                ratio=4,
                downgrade_ratio=3.9,
                privileges=["同知縣(Elite User)。"],
            ),
            _level(
                "知州(Insane User)",
                weeks=16,
                download=800 * _GIB,
                ratio=5,
                downgrade_ratio=4.9,
                privileges=["同知縣(Elite User)。"],
            ),
            _level(
                "府丞(Veteran User)",
                weeks=20,
                download=1000 * _GIB,
                ratio=6,
                downgrade_ratio=5.9,
                privileges=["封存時永久保號。"],
            ),
            _level(
                "府尹(Extreme User)",
                weeks=24,
                download=2000 * _GIB,
                ratio=7,
                downgrade_ratio=6.9,
                privileges=["永久保號。"],
            ),
            _level(
                "總督(Ultimate User)",
                weeks=28,
                download=2500 * _GIB,
                ratio=8,
                downgrade_ratio=7.9,
                privileges=["同府尹(Extreme User)。"],
            ),
            _level(
                "大臣(mTorrent Master)",
                weeks=32,
                download=3000 * _GIB,
                ratio=9,
                downgrade_ratio=8.9,
                privileges=["同府尹(Extreme User)。"],
            ),
            _level(
                "貴賓(VIP)",
                requirement="捐贈或魔力兌換等管理組授予。",
                privileges=["免除自動降級，具體權限以站點規則為準。"],
            ),
            _level(
                "退休(Retiree)",
                requirement="管理組授予。",
                privileges=["退休工作組成員。"],
            ),
            _level(
                "發佈員(Uploader)",
                requirement="管理組授予。",
                privileges=["發佈資源，具體權限以站點規則為準。"],
            ),
            _level(
                "版主(Moderator)",
                requirement="管理組授予。",
                privileges=["管理組成員。"],
            ),
            _level(
                "管理員(Administrator)",
                requirement="管理組授予。",
                privileges=["管理組成員。"],
            ),
            _level(
                "維護(Sysop)",
                requirement="管理組授予。",
                privileges=["站點開發與維護。"],
            ),
            _level(
                "主管(StaffLeader)",
                requirement="管理組授予。",
                privileges=["站點主管。"],
            ),
        ],
        "official": {
            "normal_days": 40,
            "exempt_min_level": "Extreme User",
            "exempt_levels": ["Extreme User", "府尹"],
            "zero_days": 5,
            "action": "删除",
            "sources": [
                {
                    "title": "M-Team Wiki · 帳號相關",
                    "url": "https://wiki.m-team.cc/zh-tw/account-rules",
                    "quotes": [
                        "沒有流量的用戶（即上傳／下載資料都為 0）在註冊 5 天後將被刪除帳號；",
                        "未封存帳號的用戶連續 40 天不登入將被刪除帳號（某等級以上豁免）；",
                        "府尹／Extreme User 及以上等級用戶會永遠保留。",
                        "府丞／Veteran User 及以上等級用戶封存帳號（於控制面板）後不會被刪除帳號；",
                    ],
                }
            ],
        },
    },
    "pterclub.net": {
        "source_title": "站点等级与账号保留规则",
        "source_url": "https://pterclub.net/faq.php",
        "levels": [
            _level(
                "波斯猫(Peasant)",
                requirement="分享率过低时自动降级；30 天内未改善分享率将被禁用。",
                privileges=[
                    "该等级用户会面临更严厉的流控。",
                    "不能上传字幕；可以添加候选，可在做种/下载/发布时选择匿名模式。",
                ],
            ),
            _level(
                "伯曼猫(User)",
                requirement="新用户的默认级别。",
                privileges=["新用户的默认级别。"],
            ),
            _level(
                "加菲猫(Power User)",
                weeks=5,
                download=50 * _GIB,
                ratio=1.05,
                seed_points=10000,
                uploads=10,
                downgrade_ratio=0.95,
                privileges=[
                    "可以直接发布种子；可以查看邀请区；可以上传字幕和删除自己上传的字幕。"
                ],
            ),
            _level(
                "布偶猫(Elite User)",
                weeks=10,
                download=120 * _GIB,
                ratio=1.55,
                seed_points=30000,
                uploads=20,
                downgrade_ratio=1.45,
                privileges=["可以请求续种。"],
            ),
            _level(
                "雪鞋猫(Crazy User)",
                weeks=24,
                download=300 * _GIB,
                ratio=2.05,
                seed_points=80000,
                uploads=30,
                downgrade_ratio=1.95,
                privileges=["可以查看排行榜。"],
            ),
            _level(
                "暹罗猫(Insane User)",
                weeks=32,
                download=500 * _GIB,
                ratio=2.55,
                seed_points=150000,
                uploads=40,
                downgrade_ratio=2.45,
                privileges=["可以查看普通日志。"],
            ),
            _level(
                "安哥拉猫(Veteran User)",
                weeks=40,
                download=750 * _GIB,
                ratio=3.05,
                alternatives=[
                    {"seed_points": 300000, "uploads": 50},
                    {"seed_points": 900000, "uploads": 10},
                ],
                downgrade_ratio=2.95,
                privileges=[
                    "封存账号后，不会因不活跃原因被临时封禁。",
                    "可以查看其它用户的评论、帖子历史。",
                ],
            ),
            _level(
                "孟加拉猫(Extreme User)",
                weeks=48,
                download=1024 * _GIB,
                ratio=3.55,
                alternatives=[
                    {"seed_points": 600000, "uploads": 60},
                    {"seed_points": 1800000, "uploads": 10},
                ],
                downgrade_ratio=3.45,
                privileges=[
                    "初次升级赠送 1 枚永久邀请码；可 2 次无条件不活跃解封。",
                    "可以查看邀请树统计。",
                ],
            ),
            _level(
                "山东狮子猫(Ultimate User)",
                weeks=56,
                download=1536 * _GIB,
                ratio=4.05,
                alternatives=[
                    {"seed_points": 1200000, "uploads": 70},
                    {"seed_points": 3600000, "uploads": 10},
                ],
                downgrade_ratio=3.95,
                privileges=[
                    "初次升级赠送 2 枚永久邀请码；追加 1 次无条件不活跃解封。",
                    "可以查看邀请树图。",
                ],
            ),
            _level(
                "四川简州猫(Nexus Master)",
                weeks=112,
                download=3072 * _GIB,
                ratio=4.55,
                alternatives=[
                    {"seed_points": 2400000, "uploads": 100},
                    {"seed_points": 9600000, "uploads": 10},
                ],
                downgrade_ratio=4.45,
                privileges=[
                    "初次升级赠送 3 枚永久邀请码。",
                    "四川简州猫及以上用户不会因不活跃原因被临时封禁。",
                ],
            ),
            _level(
                "挪威森林猫(VIP)",
                requirement="大转盘获得/猫粮购买或管理组手动提升。",
                privileges=[
                    "只会因到期自动变更等级。",
                    "拥有黄星时期间免下载量；默认的发送邀请最低级别。",
                    "可以查看 VIP 交流区。",
                ],
            ),
            _level(
                "美国短毛猫(Retiree)",
                requirement="管理组讨论后手动提升。",
                privileges=["退休了的工作组成员；拥有黄星时期间免下载量。"],
            ),
            _level(
                "英国短毛猫(Uploader)",
                requirement="管理组讨论后手动提升。",
                privileges=[
                    "工作组成员；只会因到期自动变更等级；拥有黄星时期间免下载量。"
                ],
            ),
            _level(
                "俄罗斯蓝猫(Moderator)",
                requirement="管理组讨论后手动提升。",
                privileges=[
                    "拥有黄星时期间免下载量；可管理候选、论坛帖子、用户评论等。"
                ],
            ),
            _level(
                "中华田园猫(Administrator)",
                requirement="管理组讨论后手动提升。",
                privileges=[
                    "拥有黄星时期间免下载量；除不能改变站点设定外可以做任何事。"
                ],
            ),
            _level(
                "苏格兰折耳猫(Sysop)",
                requirement="管理组讨论后手动提升。",
                privileges=["网站开发/维护人员；可以改变站点设定，不能管理捐赠。"],
            ),
            _level(
                "阿比西尼亚猫(StaffLeader)",
                requirement="管理组讨论后手动提升。",
                privileges=["网站主管；可以做任何事。"],
            ),
        ],
        "official": {
            "normal_days": 60,
            "exempt_min_level": "Nexus Master",
            "exempt_levels": ["四川简州猫", "Nexus Master"],
            "zero_days": 7,
            "action": "禁用",
            "sources": [
                {
                    "title": "账号保留规则",
                    "url": "https://pterclub.net/rules.php",
                    "quotes": [
                        "没有流量变化的新用户在注册7天后将被禁用账号。",
                        "未封存帐号的用户连续 60 天不登录将被禁用帐号。",
                        "四川简州猫/Nexus Master及以上等级用户会永远保留，不会因不活跃原因被禁用账号。",
                    ],
                }
            ],
        },
    },
    "qingwapt.com": {
        "source_title": "站点等级与权限规则",
        "source_url": "https://wiki.qingwapt.org/docs/rules/user-management/account",
        "levels": [
            _level(
                "Peasant(青蛙卵)",
                requirement="分享率过低时自动降级；未改善分享率将被禁用。",
                privileges=["连接数受限。"],
            ),
            _level(
                "User(蝌蚪)",
                requirement="新用户的默认级别。",
                privileges=["新用户的默认级别。"],
            ),
            _level(
                "Power User(幼蛙)",
                weeks=5,
                ratio=1.0,
                alternatives=[
                    {"uploads": 50, "seed_points": 40000},
                    {"download": 150 * _GIB, "seed_points": 40000},
                ],
                privileges=["得到 1 个邀请名额；拥有网站基本权限。"],
            ),
            _level(
                "Elite User(成蛙)",
                weeks=16,
                ratio=1.0,
                alternatives=[
                    {"uploads": 120, "seed_points": 70000},
                    {"download": 300 * _GIB, "seed_points": 80000},
                ],
                privileges=["得到 2 个邀请名额；封存账号后不会被删除。"],
            ),
            _level(
                "Crazy User(妙蛙种子)",
                weeks=25,
                ratio=1.0,
                alternatives=[
                    {"uploads": 200, "seed_points": 90000},
                    {"download": 1024 * _GIB, "seed_points": 160000},
                ],
                privileges=["得到 3 个邀请名额；可以在做种/下载/发布时选择匿名模式。"],
            ),
            _level(
                "Insane User(妙蛙草)",
                weeks=36,
                ratio=1.0,
                alternatives=[
                    {"uploads": 300, "seed_points": 150000},
                    {"download": 2048 * _GIB, "seed_points": 320000},
                ],
                privileges=["得到 3 个邀请名额；可以查看普通日志。"],
            ),
            _level(
                "Veteran User(妙蛙花)",
                weeks=52,
                ratio=1.0,
                alternatives=[
                    {"uploads": 500, "seed_points": 200000},
                    {"download": 4096 * _GIB, "seed_points": 640000},
                ],
                privileges=[
                    "得到 4 个邀请名额；可以查看其它用户的评论、帖子历史。",
                    "veteran及以上用户会永远保留账号。",
                ],
            ),
            _level(
                "Extreme User(mega妙蛙花)",
                weeks=60,
                ratio=1.0,
                alternatives=[
                    {"uploads": 650, "seed_points": 280000},
                    {"download": 8192 * _GIB, "seed_points": 1280000},
                ],
                privileges=["得到 4 个邀请名额；可以更新过期的外部信息。"],
            ),
            _level(
                "Ultimate User(极巨化妙蛙花)",
                weeks=100,
                ratio=1.0,
                alternatives=[
                    {"uploads": 800, "seed_points": 400000},
                    {"download": 16384 * _GIB, "seed_points": 2560000},
                ],
                privileges=["得到 5 个邀请名额。"],
            ),
            _level(
                "SVIP(闪光妙蛙花)",
                requirement="已绝版，无法以任何方式获取。",
                privileges=["和 VIP 权限完全相同，免除自动降级，但计算下载量。"],
            ),
            _level(
                "VIP(贵宾)",
                requirement="向公益组织捐赠或用蝌蚪兑换；到期后降级至对应等级。",
                privileges=["和 SVIP 权限完全相同，免除自动降级，且不计算下载量。"],
            ),
            _level(
                "Retiree(养老族)",
                requirement="工作组退休待遇，由管理员授予。",
                privileges=["免除自动降级。"],
            ),
            _level(
                "Uploader(发布员)",
                requirement="工作组申请审批后分配。",
                privileges=["在职工作组成员，免除自动降级。"],
            ),
            _level(
                "Moderator(总版主)",
                requirement="满足条件后由站点主动联系。",
                privileges=["在职版主，免除自动降级。"],
            ),
            _level(
                "Administrator(管理员)",
                requirement="在职网站管理员。",
                privileges=["免除自动降级。"],
            ),
            _level(
                "Sysop(维护开发员)",
                requirement="在职网站管理员。",
                privileges=["免除自动降级。"],
            ),
            _level(
                "Staff Leader(主管)",
                requirement="在职网站管理员。",
                privileges=["免除自动降级。"],
            ),
        ],
        "official": {
            "normal_days": 90,
            "exempt_min_level": "Veteran User",
            "exempt_levels": ["Veteran User", "妙蛙花"],
            "zero_days": 7,
            "action": "封禁",
            "sources": [
                {
                    "title": "站点等级与账号规则",
                    "url": "https://wiki.qingwapt.org/docs/rules/user-management/account",
                    "quotes": [
                        "Veteran User(妙蛙花)：veteran及以上用户会永远保留账号。",
                        "未封存账号的用户连续90天不登录将被封禁帐号。",
                        "没有流量的用户（即上传、下载数据都为0）连续7天不登录，或注册满15天将被封禁账号。",
                    ],
                }
            ],
        },
    },
    "discfan.net": {
        "source_title": "站点等级与账号保留规则",
        "source_url": "https://discfan.net/rules.php",
        "levels": [
            _level(
                "乞丐(Peasant)",
                requirement="分享率过低时自动降级；7 天内未改善分享率将被禁用。",
                privileges=["连接数受限；不能直接发布资源，但可添加候选区。"],
            ),
            _level(
                "凡人(User)",
                requirement="新用户的默认级别。",
                privileges=[
                    "拥有下载权限；不能直接发布资源但可添加候选；可以上传字幕。"
                ],
            ),
            _level(
                "炼气(Power User)",
                weeks=4,
                seed_points=40000,
                download=50 * _GIB,
                ratio=1.05,
                downgrade_ratio=0.95,
                privileges=[
                    "首次升级获得 1 个永久邀请名额；可直接发布种子；可请求续种。"
                ],
            ),
            _level(
                "筑基(Elite User)",
                weeks=8,
                seed_points=80000,
                download=120 * _GIB,
                ratio=1.55,
                downgrade_ratio=1.45,
                privileges=["首次升级获得 2 个永久邀请名额；允许购买邀请。"],
            ),
            _level(
                "结丹(Crazy User)",
                weeks=15,
                seed_points=150000,
                download=300 * _GIB,
                ratio=2.05,
                downgrade_ratio=1.95,
                privileges=["首次升级获得 3 个永久邀请名额；可以查看特别区种子。"],
            ),
            _level(
                "元婴(Insane User)",
                weeks=25,
                seed_points=250000,
                download=500 * _GIB,
                ratio=2.55,
                downgrade_ratio=2.45,
                privileges=["首次升级获得 4 个永久邀请名额；可以查看一般日志。"],
            ),
            _level(
                "化神(Veteran User)",
                weeks=40,
                seed_points=400000,
                download=750 * _GIB,
                ratio=3.05,
                downgrade_ratio=2.95,
                privileges=[
                    "首次升级获得 6 个永久邀请名额；可以查看其他用户的评论和帖子历史。",
                    "化神(Veteran User)及以上等级用户会永远保留。",
                ],
            ),
            _level(
                "炼虚(Extreme User)",
                weeks=60,
                seed_points=600000,
                download=1024 * _GIB,
                ratio=3.55,
                downgrade_ratio=3.45,
                privileges=["首次升级获得 8 个永久邀请名额。"],
            ),
            _level(
                "合体(Ultimate User)",
                weeks=80,
                seed_points=800000,
                download=1536 * _GIB,
                ratio=4.05,
                downgrade_ratio=3.95,
                privileges=["首次升级获得 10 个永久邀请名额；可以查看种子文件结构。"],
            ),
            _level(
                "大乘(Nexus Master)",
                weeks=100,
                seed_points=1000000,
                download=3072 * _GIB,
                ratio=4.55,
                downgrade_ratio=4.45,
                privileges=[
                    "首次升级获得 20 个永久邀请名额；普通用户可到达的最高级别。"
                ],
            ),
            _level(
                "贵宾(VIP)",
                requirement="管理员分配、捐赠或魔力兑换。",
                privileges=["不计下载量，免除自动降级；做种双倍魔力；不受 H&R 约束。"],
            ),
            _level(
                "发布员(Uploader)",
                requirement="自荐申请并由管理员授予。",
                privileges=["免除自动降级；可查看被禁止的种子。"],
            ),
            _level(
                "总护法(Moderator)",
                requirement="管理组成员。",
                privileges=["可以管理组信箱与论坛日常事务。"],
            ),
            _level(
                "副堂主",
                requirement="管理组成员。",
                privileges=["负责管理站点日常事务。"],
            ),
            _level(
                "军师",
                requirement="管理组成员，站点开发/维护人员。",
                privileges=["除不能管理捐赠外可以做任何事情。"],
            ),
            _level(
                "堂主",
                requirement="管理组成员，站点主管。",
                privileges=["可以做任何事。"],
            ),
        ],
        "official": {
            "normal_days": 150,
            "exempt_min_level": "Veteran User",
            "exempt_levels": ["Veteran User", "化神"],
            "zero_days": 7,
            "action": "删除",
            "sources": [
                {
                    "title": "账号保留规则",
                    "url": "https://discfan.net/rules.php",
                    "quotes": [
                        "化神(Veteran User)及以上等级用户会永远保留；",
                        "未封存账号的用户连续150天不登录将被删除帐号；",
                        "没有流量的用户（即上传/下载数据都为0）如果连续7天不登录，或者注册时间满7天没有流量记录，将被删除账号；",
                    ],
                }
            ],
        },
    },
    "sunnypt.top": {
        "source_title": "站点等级规则",
        "source_url": "https://sunnypt.top/",
        "levels": [
            _level("User", requirement="新用户默认等级。"),
            _level(
                "Power User",
                weeks=4,
                download=50 * _GIB,
                ratio=1.05,
                seed_points=40000,
                downgrade_ratio=0.95,
                privileges=[
                    "得到一个邀请名额",
                    "可以直接发布种子",
                    "可以查看 NFO 文档与用户列表",
                ],
            ),
            _level(
                "Elite User",
                weeks=8,
                download=120 * _GIB,
                ratio=1.55,
                seed_points=80000,
                downgrade_ratio=1.45,
                privileges=["封存账号后不会被删除"],
            ),
            _level(
                "Crazy User",
                weeks=15,
                download=300 * _GIB,
                ratio=2.05,
                seed_points=150000,
                downgrade_ratio=1.95,
                privileges=["得到两个邀请名额", "可以在做种/下载/发布时选择匿名模式"],
            ),
            _level(
                "Insane User",
                weeks=25,
                download=500 * _GIB,
                ratio=2.55,
                seed_points=250000,
                downgrade_ratio=2.45,
                privileges=["可以查看普通日志"],
            ),
            _level(
                "Veteran User",
                weeks=40,
                download=750 * _GIB,
                ratio=3.05,
                seed_points=400000,
                downgrade_ratio=2.95,
                privileges=[
                    "得到三个邀请名额",
                    "Veteran User 及以上用户会永远保留账号",
                ],
            ),
            _level(
                "Extreme User",
                weeks=60,
                download=_TIB,
                ratio=3.55,
                seed_points=600000,
                downgrade_ratio=3.45,
                privileges=["可以更新过期的外部信息", "可以查看 Extreme User 论坛"],
            ),
            _level(
                "Ultimate User",
                weeks=80,
                download=1.5 * _TIB,
                ratio=4.05,
                seed_points=800000,
                downgrade_ratio=3.95,
                privileges=["得到五个邀请名额"],
            ),
            _level(
                "Nexus Master",
                weeks=100,
                download=3 * _TIB,
                ratio=4.55,
                seed_points=1000000,
                downgrade_ratio=4.45,
                privileges=["得到十个邀请名额"],
            ),
        ],
    },
    "piggo.me": {
        "source_title": "站点等级规则",
        "source_url": "https://piggo.me/",
        "levels": [
            _level(
                "猪仔(Power User)",
                weeks=4,
                download=100 * _GIB,
                ratio=2.0,
                seed_points=40000,
                downgrade_ratio=1.95,
                privileges=[
                    "可以直接发布种子",
                    "可以查看 NFO 文档与用户列表",
                    "可以查看排行榜",
                ],
            ),
            _level(
                "香猪(Elite User)",
                weeks=8,
                download=300 * _GIB,
                ratio=2.5,
                seed_points=80000,
                downgrade_ratio=2.45,
                privileges=["香猪(Elite User)及以上用户封存账号后不会被删除"],
            ),
            _level(
                "野猪(Crazy User)",
                weeks=15,
                download=500 * _GIB,
                ratio=3.0,
                seed_points=150000,
                downgrade_ratio=2.95,
                privileges=[
                    "得到一个永久邀请名额",
                    "可以在做种/下载/发布时选择匿名模式",
                ],
            ),
            _level(
                "猪王(Insane User)",
                weeks=25,
                download=_TIB,
                ratio=3.5,
                seed_points=250000,
                downgrade_ratio=3.45,
                privileges=["可以查看普通日志"],
            ),
            _level(
                "猪妖(Veteran User)",
                weeks=40,
                download=2 * _TIB,
                ratio=4.0,
                seed_points=400000,
                downgrade_ratio=3.95,
                privileges=["得到两个永久邀请名额", "可以查看其它用户的评论、帖子历史"],
            ),
            _level(
                "二师兄(Extreme User)",
                weeks=60,
                download=3 * _TIB,
                ratio=4.5,
                seed_points=600000,
                downgrade_ratio=4.45,
                privileges=[
                    "可以更新过期的外部信息",
                    "可以查看二师兄(Extreme User)论坛",
                ],
            ),
            _level(
                "净坛使者(Ultimate User)",
                weeks=80,
                download=4 * _TIB,
                ratio=5.0,
                seed_points=800000,
                downgrade_ratio=4.95,
                privileges=["得到三个邀请名额"],
            ),
            _level(
                "天蓬元帅(Nexus Master)",
                weeks=100,
                download=6 * _TIB,
                ratio=6.0,
                seed_points=1000000,
                downgrade_ratio=5.95,
                privileges=[
                    "得到五个邀请名额",
                    "天蓬元帅(Nexus Master)及以上用户会永远保留账号",
                ],
            ),
        ],
    },
    "keepfrds.com": {
        "source_title": "站点等级规则",
        "source_url": "https://pt.keepfrds.com/",
        "levels": [
            _level("User", requirement="新用户默认等级。"),
            _level(
                "Power User",
                weeks=5,
                download=50 * _GIB,
                ratio=1.0,
                bonus=3200,
                privileges=[
                    "请求续种",
                    "查看排行榜",
                    "查看其它用户的种子历史",
                    "使用魔力值",
                ],
            ),
            _level(
                "Elite User",
                weeks=10,
                download=150 * _GIB,
                ratio=1.5,
                bonus=19200,
                privileges=[
                    "封存账号后不会被删除",
                    "查看排行榜、IMDB/Douban Top 榜单和论坛邀请区",
                ],
            ),
            _level(
                "Crazy User",
                weeks=15,
                download=300 * _GIB,
                ratio=2.0,
                bonus=76800,
                privileges=["在做种/下载时选择匿名模式", "使用自动合集功能"],
            ),
            _level(
                "Insane User",
                weeks=30,
                download=500 * _GIB,
                ratio=2.5,
                bonus=256000,
                privileges=["查看普通日志"],
            ),
            _level(
                "Veteran User",
                weeks=60,
                download=_TIB,
                ratio=3.5,
                bonus=640000,
                privileges=["查看其它用户的评论、帖子历史", "永远保留账号"],
            ),
            _level(
                "Extreme User",
                weeks=90,
                download=2 * _TIB,
                ratio=4.0,
                bonus=1280000,
                privileges=["上传量按照等级对应的限速计算"],
            ),
            _level(
                "Ultimate User",
                weeks=120,
                download=3 * _TIB,
                ratio=4.5,
                bonus=1920000,
                privileges=["上传速度限制提升为普通用户的二倍"],
            ),
            _level(
                "Nexus Master",
                weeks=150,
                download=4 * _TIB,
                ratio=5.0,
                bonus=2560000,
                privileges=["除数据考核外，其他权利等同于 VIP，包括没有上传速度限制"],
            ),
        ],
    },
    "open.cd": {
        "source_title": "站点等级规则",
        "source_url": "https://www.open.cd/",
        "levels": [
            _level("User", requirement="新用户默认等级。"),
            _level(
                "常在-正七品(Power User)",
                weeks=5,
                download=20 * _GIB,
                ratio=1.5,
                requirement="注册至少 5 周、分享率大于 1.5，且下载 20GB 或发布 5 个种子。",
                privileges=[
                    "得到一个邀请名额",
                    "可以请求续种",
                    "可以查看排行榜与其它用户的种子历史",
                ],
            ),
            _level(
                "贵人-正六品(Elite User)",
                weeks=10,
                download=60 * _GIB,
                ratio=2.0,
                requirement="注册至少 10 周、分享率大于 2.0，且下载 60GB 或发布 20 个种子。",
                privileges=[
                    "得到两个邀请名额",
                    "封存账号后规定时间内不会被删除",
                    "发布三个种子后可直接发布",
                ],
            ),
            _level(
                "良媛-正五品(Crazy User)",
                weeks=15,
                download=200 * _GIB,
                ratio=2.5,
                requirement="注册至少 15 周、分享率大于 2.5，且下载 200GB 或发布 50 个种子。",
                privileges=["得到三个邀请名额", "可以在做种/下载/发布时选择匿名模式"],
            ),
            _level(
                "容华-正四品(Insane User)",
                weeks=20,
                download=400 * _GIB,
                ratio=3.0,
                requirement="注册至少 20 周、分享率大于 3.0，且下载 400GB 或发布 100 个种子。",
                privileges=["得到四个邀请名额", "可以查看普通日志"],
            ),
            _level(
                "贵嫔-正三品(Veteran User)",
                weeks=25,
                download=600 * _GIB,
                ratio=3.5,
                requirement="注册至少 25 周、分享率大于 3.5，且下载 600GB 或发布 200 个种子。",
                privileges=[
                    "得到五个邀请名额",
                    "可以查看用户列表与其它用户的评论、帖子历史",
                    "永远保留账号",
                ],
            ),
            _level(
                "淑仪-正二品(Extreme User)",
                weeks=25,
                download=_TIB,
                ratio=4.0,
                requirement="注册至少 25 周、分享率大于 4.0，且下载 1TB 或发布 300 个种子。",
                privileges=["得到六个邀请名额", "可以更新过期的外部信息"],
            ),
            _level(
                "贵妃-正一品(Ultimate User)",
                weeks=30,
                download=2 * _TIB,
                ratio=4.5,
                requirement="注册至少 30 周、分享率大于 4.5，且下载 2TB 或发布 450 个种子。",
                privileges=["得到七个邀请名额", "查看种子文件的结构"],
            ),
            _level(
                "皇后(Nexus Master)",
                weeks=30,
                download=3 * _TIB,
                ratio=5.0,
                requirement="注册至少 30 周、分享率大于 5.0，且下载 3TB 或发布 600 个种子。",
                privileges=["得到十个邀请名额"],
            ),
        ],
    },
    "pttime.org": {
        "source_title": "校验用户等级",
        "source_url": "https://www.pttime.org/action.php?type=vertify_class",
        "levels": [
            _level(
                "Peasant", requirement="分享率过低时自动降级，7 天内未改善将被封禁。"
            ),
            _level(
                "User",
                requirement="新用户默认等级；下载量小于 100GB 时不参与升级或降级。",
            ),
            _level(
                "Power User",
                weeks=4,
                download=512 * _GIB,
                ratio=1.05,
                downgrade_ratio=0.95,
                privileges=["首次升级获得两个邀请名额"],
            ),
            _level(
                "Elite User",
                weeks=8,
                download=2048 * _GIB,
                ratio=1.55,
                downgrade_ratio=1.45,
                privileges=["首次升级获得两个邀请名额"],
            ),
            _level(
                "Crazy User",
                weeks=15,
                download=4096 * _GIB,
                ratio=2.05,
                downgrade_ratio=1.95,
            ),
            _level(
                "Insane User",
                weeks=25,
                download=8192 * _GIB,
                ratio=2.55,
                downgrade_ratio=2.45,
            ),
            _level(
                "Veteran User",
                weeks=52,
                download=16384 * _GIB,
                ratio=3.05,
                downgrade_ratio=2.95,
            ),
            _level(
                "Extreme User",
                weeks=80,
                download=25000 * _GIB,
                ratio=3.55,
                downgrade_ratio=3.45,
            ),
            _level(
                "Ultimate User",
                weeks=104,
                download=45000 * _GIB,
                ratio=4.05,
                downgrade_ratio=3.95,
            ),
            _level(
                "Nexus Master",
                weeks=130,
                download=90000 * _GIB,
                ratio=4.55,
                downgrade_ratio=4.45,
            ),
        ],
    },
    "monikadesign.uk": {
        "source_title": "用户等级 User Groups",
        "source_url": "https://monikadesign.uk/pages/7",
        "levels": [
            _level(
                "User",
                requirement="新用户默认等级。",
                privileges=["可以正常下载/上传，访问论坛"],
            ),
            _level(
                "PowerUser",
                weeks=_weeks(30),
                upload=_TIB,
                privileges=["访问邀请区"],
            ),
            _level(
                "SuperUser",
                weeks=_weeks(60),
                upload=2 * _TIB,
                privileges=["访问邀请区"],
            ),
            _level(
                "ExtremeUser",
                weeks=_weeks(90),
                upload=5 * _TIB,
                privileges=["自动通过候选", "访问邀请区"],
            ),
            _level(
                "InsaneUser",
                weeks=_weeks(180),
                upload=10 * _TIB,
                privileges=["自动通过候选", "访问邀请区"],
            ),
            _level(
                "Veteran",
                weeks=_weeks(360),
                upload=15 * _TIB,
                privileges=["个人全局双倍上传", "自动通过候选", "访问邀请区"],
            ),
            _level(
                "Seeder",
                weeks=_weeks(30),
                seeding_size=3 * _TIB,
                average_seeding_time=30 * 86400,
                privileges=["自动通过候选", "访问邀请区"],
            ),
            _level(
                "Archivist",
                weeks=_weeks(90),
                seeding_size=10 * _TIB,
                average_seeding_time=60 * 86400,
                privileges=["个人全局免费", "自动通过候选", "访问邀请区"],
            ),
        ],
    },
    "stageabove.top": _STAGEABOVE_PRESET,
    "hudbt.hust.edu.cn": _BUTTERFLY_PRESET,
    "zeus.hamsters.space": _BUTTERFLY_PRESET,
}


def normalize_domain(domain: str) -> str:
    return (domain or "").strip().lower().rstrip(".").removeprefix("www.")


def get_preset(domain: str) -> dict[str, Any] | None:
    normalized = normalize_domain(domain)
    if normalized in PRESETS:
        return PRESETS[normalized]
    # 兼容 kp.m-team.cc 等子域名入口，按最长匹配回退到主域名预设。
    for key in sorted(PRESETS, key=len, reverse=True):
        if normalized.endswith("." + key):
            return PRESETS[key]
    return None
