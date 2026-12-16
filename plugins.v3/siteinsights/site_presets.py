"""内置站点等级与保号规则预设（规则页需登录或为自定义解析的站点）。"""

from __future__ import annotations

from typing import Any

_GIB = 1024**3


def _level(name: str, **extra: Any) -> dict[str, Any]:
    return {"name": name, **extra}


PRESETS: dict[str, dict[str, Any]] = {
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
}


def normalize_domain(domain: str) -> str:
    return (domain or "").strip().lower().rstrip(".").removeprefix("www.")


def get_preset(domain: str) -> dict[str, Any] | None:
    return PRESETS.get(normalize_domain(domain))
