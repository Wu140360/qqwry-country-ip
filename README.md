# qqwry-country-ip

给 mosdns 用的国家级 GeoIP 库：**7 个 IP 数据源并集 + 多源聚合裁决**，IPv4 / IPv6 都有，输出 mosdns 直接加载的 v2ray `geoip.dat`。

## 数据源

| # | 源 | 内容 | 更新 | 许可 |
| --- | --- | --- | --- | --- |
| 1 | [nmgliangwei/qqwry.ipdb](https://github.com/nmgliangwei/qqwry.ipdb) | 纯真数据库 IPIP.net 格式版，只取 `country_code`，丢掉省/市/区县/运营商/拥有者域名 | 每周 | 原作者及纯真（CZ88.NET） |
| 2 | [Loyalsoldier/geoip](https://github.com/Loyalsoldier/geoip) `geoip.dat` | MaxMind GeoLite2 国家段 + 中国大陆运营商 IP + `cloudflare`/`google`/`telegram` 等服务与 CDN 类别 | 每周四 | CC BY-SA 4.0 |
| 3 | [sapics/ip-location-db](https://github.com/sapics/ip-location-db) `user-country` | RIR/BGP/geofeed 汇编，终端用户所在国（其 README 标称与 GeoLite2 一致率 97.49%） | **每日** | PDDL 1.0 |
| 4 | 同上 `server-country` | 物理服务器/中继点所在国，与 user-country 互补 | **每日** | PDDL 1.0 |
| 5 | 同上 `geolite2-country` | MaxMind GeoLite2 Country 官方转换（与 #2 同源，但**每周两次**比 #2 的每周四更快） | 每周两次 | CC BY-SA 4.0 |
| 6 | 同上 `dbip-country` | DB-IP IP-to-Country Lite，独立商业库精简版 | 月度 | CC BY 4.0 |
| 7 | 同上 `iptoasn-country` | IPtoASN 的 ASN 注册国 | **每日** | PDDL 1.0 |
| 基准 | 五家 RIR `delegated` | AFRINIC / APNIC / ARIN / LACNIC / RIPE NCC 的 `allocated`/`assigned`，**权威基准 + 兜底**，不进并集版 | 每日拉取 | 各 RIR / NRO 条款 |

后 5 个统一走 [sapics/ip-location-db](https://github.com/sapics/ip-location-db) 的滚动 `latest` Release：一份 `start,end,country_code` 格式、逐文件 sha256 校验、无需账号或 license key，正好适合公开 CI 的洗库链。

**为什么没纳入其它常见库**：IP2Location LITE 与 IPInfo 需要账号 token，公开 CI 里不可复现；`download.db-ip.com` 直链在 CI 网络里不稳定，且 sapics 已提供其 CC BY 4.0 转换版；[ip2region](https://github.com/lionsoul2014/ip2region) 是城市级中文库、官方明确写「不定期更新」，国家码还要额外映射，不符合"活跃 + 国家级"的定位。

聚合方法论参考《[踩坑记：免费 IP 归属地接口被限流后，我们自建了一个多源聚合查询服务](https://bbs.7ehl.com/thread-34-1-2.html#1)》：**多源"聚合"不等于投票**，而是「分场景取信 + 权威兜底 + 人工修正表 + 不确定性显性化 + 洗库链」。

## 三种产物，三种语义

| 文件 | 语义 | 下载 |
| --- | --- | --- |
| `geoip-only-cn-private.dat` | **推荐**：`cn` + `private`，全部 7 源的并集。直接替换 mosdns 自带 geoip.dat，`provider:geoip:cn` 一行都不用改 | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/geoip-only-cn-private.dat) · [jsDelivr 国内加速](https://cdn.jsdelivr.net/gh/Wu140360/qqwry-country-ip@main/geoip-only-cn-private.dat) |
| `geoip.dat` | **并集版**：同名 tag 取全部源并集，重叠/相邻网段归并去重。261 个 tag（250 国家 + 11 服务/特殊类别） | [Release 固定链接](https://github.com/Wu140360/qqwry-country-ip/releases/latest/download/geoip.dat) |
| `geoip-resolved.dat` | **裁决版**：国家 tag 互斥（同一 IP 只属于一个国家），服务 tag 原样保留。适合按具体国家分流且在意规则顺序依赖的场景 | [Release 固定链接](https://github.com/Wu140360/qqwry-country-ip/releases/latest/download/geoip-resolved.dat) |
| `cn.txt` | 并集版的 CN CIDR 纯文本，给 `ip_set` 或其它工具 | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/cn.txt) |
| `accuracy.json` | RIR 权威基准抽样对账报告（各源一致率） | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/accuracy.json) |
| `review-queue.csv.gz` | 待核对队列：任意两源国家判定不一致的网段 | [Release 固定链接](https://github.com/Wu140360/qqwry-country-ip/releases/latest/download/review-queue.csv.gz) |
| `version.json` | 全部源的版本/指纹、优先级、CIDR 数、cn 与服务类别重叠统计、各文件 sha256 | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/version.json) |

**加源会让产物变大，这是预期内的**。两源时代并集版 14.1 MB / 极简版 120 KB；7 源上线后为 **23.9 MB / 329 KB**（并集版 1,450,703 条 CIDR，裁决版 21.2 MB）。原因不是加脏数据，而是更多源把网段之间的碎片空隙补上、并纳入更多 IPv6 段：本地 5 源验证时，各源对 CN 的**独有** IPv4 地址只占自身 CN 段的 0.0%–2.2%，说明彼此高度一致，新增的主要是边界碎片和 IPv6 覆盖。极简版三百多 KB 对 mosdns 毫无压力。

`merge.py` 内置 `assert_exact_union()`：对**每个 tag × IPv4/IPv6** 逐一比对，要求"并集版地址集合"与"全部源并集地址集合"的排序不交叠区间列表完全相等，否则构建失败。既不会漏地址，也不会把段间空隙吞进去造成误判；`version.json` 的 `source_integrity` 记录了这条断言。`verify.py` 对裁决版则断言**国家 tag 之间零重叠**、服务 tag 一个不少。

## 多源聚合（非投票）

并集版解决了"是否属于某集合"的布尔匹配，但代价是同一 IP 可以同时命中多个国家 tag。mosdns 按规则顺序匹配，这在意顺序依赖时是个坑。`geoip-resolved.dat` 按文章的方法处理：

**1. 分场景取信，优先级由权威基准量化生成**

写死的是**场景规则**，不是拍脑袋定源的顺序：先用 20 万固定种子的 IPv4 样本对每个源与 RIR delegated 做对账，按一致率降序生成优先级，并把最终顺序写进 `version.json` 的 `aggregation.priority_*` 供审计（同一批样本可复现）。

| 场景 | 判定 | 优先级 |
| --- | --- | --- |
| 国内 | 纯真或 RIR 判为 `cn` | 纯真强制置顶 → 其余按一致率 → RIR 兜底 |
| 国外 | 其余 | 按一致率 → RIR 兜底 |

服务/特殊类别（`cloudflare`、`google`、`telegram`、`cn-without-bgp`、`private` 等 11 个）**不参与国家裁决**，原样保留 dat 的多标签语义。RIR 只贡献其它源已有的 ISO 国家码，白名单外的 `eu`/`ap` 等非国家码会被丢弃。

一个实测得到的教训，正好印证文章"用权威基准做量化对账"的必要性：**基准同源会造成一致率虚高**。`iptoasn` 由 ASN 注册信息推国家，与 RIR 注册国基准几乎同源，对账拿到全场最高的 94.81%，属于循环论证。所以它仍并入并集扩大覆盖，但在裁决优先级里被强制降级到末尾，只在其它源都不覆盖时生效；`version.json` 的 `benchmark_aligned_note` 记录了这一点。同理，**基准必须新鲜**：本地开发时用 2019 年的 RIR 快照，算出来是纯真 93.94% > MaxMind 92.08%（排序倒挂），换成 CI 拉取的当日 RIR 后恢复为 MaxMind > 纯真。陈旧基准会把结论带偏。

**2. 人工修正表优先级最高**

[`corrections.txt`](corrections.txt) 按网段覆盖，专门处理"登记在 A 国、实际跑在 B 国"这种**多个源会一起错**的情况（投票救不回来）：

```
force,us,1.2.3.0/24,跨境 hosting：注册地 CN 实际跑在 US
remove,cn,203.0.113.0/24,人工核对后确认非境内
```

`force` 覆盖一切优先级，`remove` 可从任意 tag（含服务 tag）剔除网段。改完提交，下次构建自动生效。

**3. 不确定性显性化：待核对队列**

只要**任意两个源**的国家判定不一致，该网段就进 `review-queue.csv`，字段含 `ip_version,start,end,disagreeing_sources,labels,winner,scene,reason`——把"不确定"摆出来，由人采纳或忽略，而不是硬编一个答案糊弄过去。相邻且判定相同的段已合并；7 源上线后为 799,481 段，Release 里提供 7.4 MB 的 gzip 版。源越多，队列越长，这是"把不确定性显性化"的代价而非缺陷。

**4. RIR 权威基准做量化对账**

`accuracy.json` / `version.json` 给出每个源与 RIR 注册国的一致率。CI 用当日实时 RIR、20 万固定种子 IPv4 样本的实测结果：

| 源 | 一致率 | 备注 |
| --- | --- | --- |
| `server_country` | **97.02%** | PDDL 日更，物理服务器侧 |
| `user_country` | 97.00% | PDDL 日更，终端用户侧 |
| `geolite2` | 94.81% | GeoLite2 官方转换，每周两次 |
| `loyalsoldier` | 94.74% | 与文章里 MaxMind 95.0% 基本吻合 |
| `dbip` | 91.82% | DB-IP Lite，月度 |
| `qqwry` | 91.07% | 与文章里纯真 90.1% 基本吻合 |
| `iptoasn` | 95.55% | **基准同源，虚高，已降级** |
| `resolved`（裁决版） | **96.69%** | 由上述优先级生成，高于每一个非同源单源 |

由此生成的实际优先级：国内 `qqwry > server_country > user_country > geolite2 > loyalsoldier > dbip > iptoasn > rir`（纯真置顶）；国外 `server_country > user_country > geolite2 > loyalsoldier > dbip > qqwry > iptoasn > rir`。两个 PDDL 日更源排在最前，是这次扩源最直接的收益。

⚠️ RIR 的 `cc` 是**注册国**而非物理位置，跨境 hosting / anycast 会让所有源一起错；一致率的分母是「该源有国家标签且 RIR 也有标签」的样本，用途是**比较与量化**，不是绝对准确率，更不能直接当成优先级结论（见上面 iptoasn 的例子）。

**5. 洗库链**

CI 每天定时拉全源（2 个原库 + 5 个 sapics CSV × IPv4/IPv6 + 五家 RIR delegated）→ 逐文件 sha256 校验 → 抽样对账 → 并集版 + 裁决版 + 报告 → 校验 → 提交 → 发布。全自动，库只在服务端（Actions runner）一处更新，客户端只认下载链接。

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

需要按具体国家分流（`provider:geoip:jp`）或用 `provider:geoip:cloudflare` / `provider:geoip:telegram` 这类服务类别时，改用 Release 里的 `geoip.dat`；若在意"同一 IP 同时命中多个国家 tag"导致的规则顺序依赖，改用 `geoip-resolved.dat`。三者 tag 名称一致，切换只改 `file` 路径。

想用纯文本列表做 ipset / 排除内网：

```yaml
plugins:
  - tag: cn_ip
    type: ip_set
    args:
      files:
        - /etc/mosdns/cn.txt
```

> 替换前确认配置里只用到 `provider:geoip:cn` 和 `provider:geoip:private`。三个 dat 都不含 `geolocation-!cn` 之类派生类别。

## 与 mosdns 自带 geoip.dat 的差异

- **CN 段更全**：自带库通常是 `geoip-only-cn-private.dat`（MaxMind + 运营商 IP）；这里并上纯真、DB-IP、user/server-country 等 7 源的 CN 段并按区间归并去重，漏判国内 IP 的概率更低。
- **粒度只有国家**：没有省、市、ASN 类别；但 Loyalsoldier 侧的服务/CDN 类别、中国大陆 `cn-without-bgp` 类别都保留了。CIDR 最细到 /32、/128，那是网段划分粒度，不是地理标注精度。
- **`private` 是并集**：RFC 标准特殊用途网段 + Loyalsoldier 的 `PRIVATE`；上游纯真标注的"保留地址/未分配地址"海量 IPv6 碎片不收录。
- **多标签重叠**（并集版）：dat 格式允许同一 IP 属于多个 tag。`version.json` 的 `cn_overlap_with_service_tags` 记录了 `cn` 与服务类别的重叠，主要是 `cn-without-bgp`（本来就是 CN 子集）；其余 CDN 类别与 `cn` 仅少量 IPv4 地址和个别 IPv6 /64 重叠，按配置里的规则顺序匹配即可。裁决版消除的是**国家 tag 之间**的重叠，服务 tag 仍可重叠。

## 自动更新

- `.github/workflows/build.yml` 每天 UTC 19:23 检查全部上游：纯真用 4 KiB 的 HTTP Range 读 ipdb 元数据 `build` 时间戳，Loyalsoldier 用 76 字节的 `geoip.dat.sha256sum`，RIR 用五份 delegated 的合并指纹，sapics 用 10 份 CSV 的合并指纹。全部没变就空跑。
- 任一变化即下载全量 → `merge.py` 并集去重（含全源并集等价断言）→ `aggregate.py` 量化优先级裁决 + RIR 对账 + 修正表 + 待核对队列 → `verify.py` 校验 protobuf / 互斥性 / sha256 → 提交小文件 → 刷新 `latest` Release。sapics 资产下载失败时自动退回其 git tag 镜像，并跳过缺失源而不是让构建挂掉。
- 也可以到 Actions 页手动 `Run workflow`，勾选 `force` 无视时间戳强制重建。
- 构建与推送使用 Actions 自带的 `GITHUB_TOKEN`，仓库里**不需要、也不应存放任何个人访问令牌**。

## 校验

```bash
sha256sum -c SHA256SUMS                      # 仓库内的极简版与 cn.txt
sha256sum -c geoip.dat.sha256                # 从 Release 下载的并集版
sha256sum -c geoip-resolved.dat.sha256       # 从 Release 下载的裁决版
python3 verify.py geoip.dat                  # 纯标准库，无需 pip install
python3 verify.py geoip-resolved.dat         # 额外断言国家 tag 互斥、服务 tag 齐全
```

## 本地构建

```bash
curl -fsSL -o qqwry.ipdb https://raw.githubusercontent.com/nmgliangwei/qqwry.ipdb/main/qqwry.ipdb
curl -fsSL -o ls-geoip.dat https://cdn.jsdelivr.net/gh/Loyalsoldier/geoip@release/geoip.dat
# 10 份 sapics CSV 放进 sources/，5 份 RIR delegated 放进 rir/（URL 见工作流）
python3 merge.py --qqwry qqwry.ipdb --loyalsoldier ls-geoip.dat --sources-dir sources --out .
python3 aggregate.py --qqwry qqwry.ipdb --loyalsoldier ls-geoip.dat \
  --sources-dir sources --rir-dir rir --out .
python3 verify.py geoip.dat && python3 verify.py geoip-resolved.dat
```

`build.py` / `merge.py` / `aggregate.py` / `rir.py` / `sources.py` / `verify.py` 只用 Python 标准库。只想用纯真单源时：`python3 build.py --input qqwry.ipdb --out .`。

## 数据许可与署名

- 纯真侧 IP 地理数据的版权归原作者及纯真（CZ88.NET）所有；上游 `nmgliangwei/qqwry.ipdb`、`metowolf/qqwry.ipdb` 的相关授权同样适用。
- **This product includes GeoLite2 data created by MaxMind, available from [MaxMind](https://www.maxmind.com)**，遵循 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) 与 GeoLite2 EULA；并致谢 [Loyalsoldier/geoip](https://github.com/Loyalsoldier/geoip) 及 [gaoyifan/china-operator-ip](https://github.com/gaoyifan/china-operator-ip)。
- `dbip-country` 数据来源 [DB-IP](https://db-ip.com/)，遵循 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)：**IP Geolocation by DB-IP**。
- `user-country` / `server-country` / `iptoasn-country` 遵循 [PDDL 1.0](https://opendatacommons.org/licenses/pddl/1.0/)（公共领域贡献，无需署名），由 [sapics/ip-location-db](https://github.com/sapics/ip-location-db) 汇编 RIR/BGP/geofeed 等公开网络数据。
- RIR `delegated` 统计数据的使用遵循各 RIR / NRO 的条款，仅作国家判定基准与兜底，不作为地理位置声明。
- 本仓库的合并产物属演绎作品，按其中限制最严格的 CC BY-SA 4.0 分发；脚本代码可自由使用，不主张任何数据权利，使用前请自行确认合规要求。
