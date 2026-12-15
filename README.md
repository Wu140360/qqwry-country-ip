# qqwry-country-ip

给 mosdns 用的国家级 GeoIP 库：**两个数据源合并 + 去重**，IPv4 / IPv6 都有，输出 mosdns 直接加载的 v2ray `geoip.dat`。

| 源 | 内容 | 更新 |
| --- | --- | --- |
| [nmgliangwei/qqwry.ipdb](https://github.com/nmgliangwei/qqwry.ipdb) | 纯真数据库 IPIP.net 格式版，只取 `country_code`（ISO 国家码），丢掉省/市/区县/运营商/拥有者域名 | 跟随纯真官网，每周 |
| [Loyalsoldier/geoip](https://github.com/Loyalsoldier/geoip) `geoip.dat` | MaxMind GeoLite2 国家段 + 中国大陆运营商 IP + `cloudflare` / `google` / `telegram` 等服务与 CDN 类别 | 每周四自动构建 |

**合并口径**：同名 tag 取两个源的**并集**，把重叠与相邻网段归并成最小对齐 CIDR 集（这就是去重）；不做跨 tag 的排他处理，保留 dat 格式天生的多标签语义。所有 tag 统一小写——mosdns 加载 dat 时会 `strings.ToLower(country_code)` 并用 map 保存，**同一个小写 tag 只能出现一次**，所以合并时大写 `CN`/`CLOUDFLARE` 会与小写 `cn`/`cloudflare` 归到一起，绝不会产生重复条目。

## 产物

| 文件 | 大小 | 内容 | 下载 |
| --- | --- | --- | --- |
| `geoip-only-cn-private.dat` | ~120 KB | **推荐**：`cn` + `private`，两源并集。直接替换 mosdns 自带 geoip.dat，`provider:geoip:cn` 一行都不用改 | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/geoip-only-cn-private.dat) · [jsDelivr 国内加速](https://cdn.jsdelivr.net/gh/Wu140360/qqwry-country-ip@main/geoip-only-cn-private.dat) |
| `geoip.dat` | ~14 MB | 全量 261 个 tag：250 个国家/地区 + `private` / `cn-without-bgp` / `cloudflare` / `google` / `telegram` 等 11 个服务类别 | [Release 固定链接](https://github.com/Wu140360/qqwry-country-ip/releases/latest/download/geoip.dat) |
| `cn.txt` | ~136 KB | 合并后的 CN CIDR 纯文本，给 `ip_set` 或其它工具 | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/cn.txt) |
| `version.json` | — | 两个源的版本、tag 数、CIDR 数、cn 与服务类别的重叠统计、各文件 sha256 | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/version.json) |

对比：纯真原库 41.8 MB、Loyalsoldier `geoip.dat` 16.6 MB；合并去重后全量 14.1 MB（949,699 条 CIDR，反而比单用 Loyalsoldier 更小），分流极简版 120 KB。

### 为什么加了数据反而变小？

不是删东西，是**表示效率提升**，且每次构建都有断言保证：

- 261 个 tag 与 Loyalsoldier 原版完全一致，服务类别条数一条没动（`cloudflare` 899、`google` 6681、`cn-without-bgp` 13417 全部原样）；`cn` 反而从 5,431 条涨到 8,514 条（纯真补进了新段）。
- Loyalsoldier 原版自身**没有冗余**：1,072,705 条 CIDR 单独归并后仍是 1,072,705 条。变小不是"清了脏数据"。
- 真正原因是**纯真的数据填补了 Loyalsoldier 区间之间的碎片空隙**，并集连成更大的连续块，可以用更少、更粗的 CIDR 表示同样的地址集合。以 `us` 为例：IPv4 原版 131,615 条 CIDR，纯真 `us` 有 48,450 个区间，并集后只剩 42,410 个连续区间，拆成 91,669 条 CIDR —— 比原版少约 4 万条；IPv6 同理 118,522 → 65,847 条。
- 少掉的 123,006 条 CIDR 里 111,725 条是 IPv6（每条 protobuf 编码约 21 字节），光这项就省约 2.35 MB，与实际 2.57 MB 的差额吻合。
- `merge.py` 内置 `assert_exact_union()`：对**每个 tag × IPv4/IPv6** 逐一比对，要求"合并版地址集合"与"两源并集地址集合"的排序不交叠区间列表完全相等，否则直接构建失败。既不会漏地址，也不会把 CN 段之间的空隙吞进去造成误判。`version.json` 的 `source_integrity` 字段记录了这条断言。

格式：v2ray / mosdns 的 `GeoIPList` protobuf（`CIDR{bytes ip=1; uint32 prefix=2}`、`GeoIP{string country_code=1; repeated CIDR cidr=2}`），IPv4 条目 4 字节、IPv6 条目 16 字节。已用纯标准库 protobuf 解码器校验每一个 CIDR 的对齐性、tag 唯一性，以及 `cn` tag 与 `cn.txt` 完全一致；纯真单源部分还抽样比对过上游 ipdb 查询结果（CN 800 个样本、非 CN 1528 个样本，零误差）。

## 在 mosdns 里替换自带 geoip

把 `geoip-only-cn-private.dat` 放到数据目录，指过去即可，原来的 `provider:geoip:cn`、`provider:geoip:private` 完全不用改：

```yaml
data_providers:
  - tag: geoip
    file: /etc/mosdns/geoip-only-cn-private.dat
    auto_reload: true

plugins:
  - tag: match_cn_ip
    type: response_matcher
    args:
      ip:
        - 'provider:geoip:cn'
        - 'provider:geoip:private'
```

需要按具体国家分流（`provider:geoip:jp`）或用 `provider:geoip:cloudflare` / `provider:geoip:telegram` 这类服务类别时，改用 Release 里的全量 `geoip.dat`。

想用纯文本列表做 ipset / 排除内网：

```yaml
plugins:
  - tag: cn_ip
    type: ip_set
    args:
      files:
        - /etc/mosdns/cn.txt
```

## 与 mosdns 自带 geoip.dat 的差异

- **CN 段更全**：自带库通常是 `geoip-only-cn-private.dat`（MaxMind + 运营商 IP）；这里再并上纯真的 CN 段，并按区间归并去重，漏判国内 IP 的概率更低。
- **粒度只有国家**（纯真侧）：没有省、市、ASN 类别；但 Loyalsoldier 侧的服务/CDN 类别、中国大陆 `cn-without-bgp` 类别都保留了。
- **`private` 是并集**：RFC 标准特殊用途网段 + Loyalsoldier 的 `PRIVATE`；上游纯真标注的"保留地址/未分配地址"海量 IPv6 碎片不收录，这是极简版能压到 120 KB 的关键。
- **多标签重叠**：dat 格式允许同一 IP 属于多个 tag（Loyalsoldier 原版也如此，如 1.1.1.1 同属 `au` 和 `cloudflare`）。`version.json` 的 `cn_overlap_with_service_tags` 记录了 `cn` 与服务类别的重叠，主要是 `cn-without-bgp`（本来就是 CN 子集）；其余 CDN 类别与 `cn` 仅少量 IPv4 地址和个别 IPv6 /64 重叠，按配置里的规则顺序匹配即可。

## 自动更新

- `.github/workflows/build.yml` 每天 UTC 19:23 检查两个上游：纯真用 4 KiB 的 HTTP Range 读 ipdb 元数据 `build` 时间戳，Loyalsoldier 用 76 字节的 `geoip.dat.sha256sum`；两者都没变就空跑。
- 任一变化即下载全量 → `merge.py` 合并去重 → `verify.py` 校验 protobuf 与 sha256 → 提交小文件 → 刷新 `latest` Release。
- 也可以到 Actions 页手动 `Run workflow`，勾选 `force` 无视时间戳强制重建。
- 构建与推送使用 Actions 自带的 `GITHUB_TOKEN`，仓库里**不需要、也不应存放任何个人访问令牌**。

## 校验

```bash
sha256sum -c SHA256SUMS                    # 仓库内的极简版与 cn.txt
sha256sum -c geoip.dat.sha256              # 从 Release 下载的 geoip.dat
python3 verify.py geoip.dat                # 纯标准库，无需 pip install
```

## 本地构建

```bash
curl -fsSL -o qqwry.ipdb https://raw.githubusercontent.com/nmgliangwei/qqwry.ipdb/main/qqwry.ipdb
curl -fsSL -o ls-geoip.dat https://cdn.jsdelivr.net/gh/Loyalsoldier/geoip@release/geoip.dat
python3 merge.py --qqwry qqwry.ipdb --loyalsoldier ls-geoip.dat --out .
python3 verify.py geoip.dat
```

`merge.py` / `build.py` / `verify.py` 只用 Python 标准库。只想用纯真单源时：`python3 build.py --input qqwry.ipdb --out .`。

## 数据许可与署名

- 纯真侧 IP 地理数据的版权归原作者及纯真（CZ88.NET）所有；上游 `nmgliangwei/qqwry.ipdb`、`metowolf/qqwry.ipdb` 的相关授权同样适用。
- Loyalsoldier 侧数据基于 MaxMind GeoLite2，遵循 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)；**This product includes GeoLite2 data created by MaxMind, available from [MaxMind](https://www.maxmind.com)**，并致谢 [Loyalsoldier/geoip](https://github.com/Loyalsoldier/geoip) 及 [gaoyifan/china-operator-ip](https://github.com/gaoyifan/china-operator-ip)。本仓库的合并产物属演绎作品，同样按 CC BY-SA 4.0 分发。
- 本仓库脚本代码可自由使用；不主张任何数据权利，使用前请自行确认合规要求。
