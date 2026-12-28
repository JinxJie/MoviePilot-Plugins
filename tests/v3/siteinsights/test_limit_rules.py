from app.plugins.siteinsights.limit_rules import parse_limit_quotes


def test_parse_clear_speed_and_72h_limits():
    fields = parse_limit_quotes(
        [
            "任意用户等级，单种上传速度超过125MB/S，系统自动封禁帐户。",
            "2).种子发布（包括盒子发种）或置顶后的 72 小时内，若盒子上传量已达种子体积的 3 倍，后续上传流量将不再计入统计；",
            "VIP 刷流限速 200 MiB/s。",
            "发种限速 100 MiB/s。",
            "家宽发种计算上传按2倍上传；盒子发种计算上传按单倍上传。",
            "本站采用白盒规则。",
        ]
    )
    assert fields["box"] == "白盒"
    assert fields["user"] == "125 MB/s"
    assert fields["vip"] == "200 MiB/s"
    assert fields["limit72h"] == "3倍种子体积限制"
    assert fields["upload"] == "100 MiB/s"
    assert fields["home"] == "2倍上传"
    assert fields["box_upload"] == "单倍上传"


def test_parse_ambiguous_or_missing_values_stay_blank():
    fields = parse_limit_quotes(
        [
            "盒子限速 100 MiB/s，具体以站点规则为准。",
            "上传速度限制为 50 MiB/s 或 80 MiB/s。",
            "72小时内上传量限制为种子体积的2倍，另有说明称可能为3倍。",
        ]
    )
    assert fields["box"] == ""
    assert fields["user"] == ""
    assert fields["vip"] == ""
    assert fields["limit72h"] == ""
    assert fields["upload"] == ""
    assert fields["home"] == ""
    assert fields["box_upload"] == ""


def test_parse_extended_phrasings_and_clause_attribution():
    assert parse_limit_quotes(["本站单种上传限速 100 MB/s，超速将会收到警告。"])[
        "user"
    ] == ("100 MB/s")
    assert parse_limit_quotes(["单种上传速率不得超过100M/S，一旦被系统判定将封禁。"])[
        "user"
    ] == ("100 M/s")
    assert parse_limit_quotes(["上传限速为8000Mbps，即 1000 MB/s 。"])["user"] == (
        "1000 MB/s"
    )
    assert parse_limit_quotes(["上传速度限制为 100 Mbps。"])["user"] == "12.5 MB/s"
    assert parse_limit_quotes(["当前无上传限速，下载也不限速。"])["user"] == ""
    fields = parse_limit_quotes(["普通用户单种上传限速 150 MiB/s；VIP 用户无限制。"])
    assert fields["user"] == "150 MiB/s"
    assert fields["vip"] == "无限制"
    fields = parse_limit_quotes(
        ["上传速度限制为 50 MiB/s，VIP 上传速度限制为 80 MiB/s。"]
    )
    assert fields["user"] == "50 MiB/s"
    assert fields["vip"] == "80 MiB/s"


def test_parse_72h_variants_and_equivalent_volume_wording():
    fields = parse_limit_quotes(
        [
            "2. 种子发布的72小时内，非VIP会员上传量的上限为种子体积的3倍；",
            "3. 单种上传速率不得超过100M/S，一旦被系统判定，非VIP会员将不计入该种子的任意上传量。",
        ]
    )
    assert fields["user"] == "100 M/s"
    assert fields["limit72h"] == "3倍种子体积限制"
    fields = parse_limit_quotes(
        [
            "上传：1).在官方种子发布后的72小时之内，盒子上传的流量最多统计为当次汇报下载量的3倍",
            "2).种子发布（包括盒子发种）或置顶后的 72 小时内，若盒子上传量已达种子体积的 3 倍，后续上传流量将不再计入统计；",
        ]
    )
    assert fields["limit72h"] == "3倍种子体积限制"
    assert parse_limit_quotes(
        ["盒子发种后 72 小时内，上传流量超过种子大小的 2 倍不再统计。"]
    )["limit72h"] == ("2倍种子体积限制")


def test_speed_units_are_preserved_and_non_vip_is_not_free():
    fields = parse_limit_quotes(
        [
            "非VIP不限速，VIP 用户不受此限制。",
            "单种上传速度超过100 MB/s，系统自动封禁。",
            "另一站点单种上传速度超过100 MiB/s，系统自动封禁。",
        ]
    )
    assert fields["vip"] == ""
    assert fields["user"] == ""
    assert parse_limit_quotes(["单种上传速度超过100 MB/s，系统自动封禁。"])["user"] == (
        "100 MB/s"
    )
    assert parse_limit_quotes(["单种上传速度超过100 MiB/s，系统自动封禁。"])[
        "user"
    ] == ("100 MiB/s")
