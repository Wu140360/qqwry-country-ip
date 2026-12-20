# qqwry-country-ip

给 mosdns 用的国家级 GeoIP 库：**8 个 IP 数据源（7 源并集 + ip2region 隔离参与投票）+ 血缘加权聚合裁决**，IPv4 / IPv6 都有，输出 mosdns 直接加载的 v2ray `geoip.dat`。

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
| 8 | [lionsoul2014/ip2region](https://github.com/lionsoul2014/ip2region) `ipv4_source.txt` / `ipv6_source.txt` | 社区数据 + `[Data_Updates]` Issues + GPS/WIFI 定位等自定义数据，只取最后一段 ISO 国家码 | 不定期，但仓库活跃（2026-11-24 有数据提交） | Apache-2.0 OR MIT |
| 基准 | 五家 RIR `delegated` | AFRINIC / APNIC / ARIN / LACNIC / RIPE NCC 的 `allocated`/`assigned`，**权威基准 + 兜底**，不进并集版 | 每日拉取 | 各 RIR / NRO 条款 |

中间 5 个统一走 [sapics/ip-location-db](https://github.com/sapics/ip-location-db) 的滚动 `latest` Release：一份 `start,end,country_code` 格式、逐文件 sha256 校验、无需账号或 license key，正好适合公开 CI 的洗库链。ip2region 原始数据是 7 段 `start|end|Country|Province|City|ISP|iso-alpha2-code`，最后一段就是 ISO 国家码，省/市/ISP 全部丢弃，正好国家级。

**为什么没纳入其它常见库**：IP2Location LITE 与 IPInfo 需要账号 token，公开 CI 里不可复现；`download.db-ip.com` 直链在 CI 网络里不稳定，且 sapics 已提供其 CC BY 4.0 转换版。

### ip2region 为什么单独隔离

它是这批源里**唯一带设备定位信号**（GPS/WIFI）的独立血缘，对加权投票很有价值；但它的 CN 段明显比其它源宽，直接混进布尔并集会放大误判。本地实测（IPv4，与本地可用的其它源对比）：

| 指标 | 值 |
| --- | --- |
| ip2region 的 `cn` 段 | 423,638,711 个地址（9.86% IPv4 空间） |
| 其它源的 `cn` 段 | 约 2.85–3.53 亿（约 7–8%） |
| **ip2region 独有**（其它源都没有） | **63,927,570 个地址**（占其 cn 的 15.09%） |
| 这些独有段在其它源里的标签 | 几乎全是 `tw` / `hk` / `sg` / `jp` / `us`，**不是"未覆盖"** |
| ip2region 对 RIR 一致率 | **90.18%**（CI 当日实时基准，全场最低） |

也就是说这 6400 万地址不是补覆盖，而是**其它源一致认为不是 CN、只有 ip2region 判成 CN** 的段。如果无脑并进 `cn` tag，mosdns 分流会把这批亚太/美国 IP 误判成国内走直连——正好打在你最在意的地方。

所以采取隔离策略：

- **投票版**（`geoip-resolved.dat` / `geoip-resolved-priority.dat`）：ip2region 作为第 5 个独立血缘家族参与，只有 1 票，天然被其它源制衡，还能利用 GPS/WIFI 定位信号。
- **核心并集版**（`geoip.dat` / 极简版）：仍是 7 源，语义与下载链接一个字没动。
- **可选全并集**（`geoip-with-ip2region.dat`）：显式 8 源全并集，给确实想要"最宽集合"的场景，附带明确的 cn 扩张说明。

CI 用 `actions/cache` 按 git blob sha 缓存这 113 MB 原始数据，未更新时零下载。

聚合方法论参考《[踩坑记：免费 IP 归属地接口被限流后，我们自建了一个多源聚合查询服务](https://bbs.7ehl.com/thread-34-1-2.html#1)》：**多源"聚合"不等于投票**，而是「分场景取信 + 权威兜底 + 人工修正表 + 不确定性显性化 + 洗库链」。

## 产物与语义

| 文件 | 语义 | 下载 |
| --- | --- | --- |
| `geoip-only-cn-private.dat` | **推荐**：`cn` + `private`，全部 7 源的并集。直接替换 mosdns 自带 geoip.dat，`provider:geoip:cn` 一行都不用改 | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/geoip-only-cn-private.dat) · [jsDelivr 国内加速](https://cdn.jsdelivr.net/gh/Wu140360/qqwry-country-ip@main/geoip-only-cn-private.dat) |
| `geoip.dat` | **并集版**：同名 tag 取全部源并集，重叠/相邻网段归并去重。261 个 tag（250 国家 + 11 服务/特殊类别） | [Release 固定链接](https://github.com/Wu140360/qqwry-country-ip/releases/latest/download/geoip.dat) |
| `geoip-resolved.dat` | **投票裁决版**（默认推荐）：血缘分组加权投票，国家 tag 互斥，服务 tag 原样保留 | [Release 固定链接](https://github.com/Wu140360/qqwry-country-ip/releases/latest/download/geoip-resolved.dat) |
| `geoip-resolved-priority.dat` | **旧字典序优先级版**（可选）：对 RIR 一致率更高，但整体判定锚向注册国。看重贴近 RIR 口径时选用 | [Release 固定链接](https://github.com/Wu140360/qqwry-country-ip/releases/latest/download/geoip-resolved-priority.dat) |
| `geoip-with-ip2region.dat` | **全 8 源并集**（可选，慎用）：把 ip2region 也并进来，`cn` 段会多出约 6400 万 IPv4 地址。核心 `geoip.dat` 不含它 | [Release 固定链接](https://github.com/Wu140360/qqwry-country-ip/releases/latest/download/geoip-with-ip2region.dat) |
| `cn.txt` | 并集版的 CN CIDR 纯文本，给 `ip_set` 或其它工具 | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/cn.txt) |
| `accuracy.json` | RIR 权威基准抽样对账报告（各源一致率） | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/accuracy.json) |
| `review-queue.csv.gz` | 待核对队列：任意两源国家判定不一致的网段 | [Release 固定链接](https://github.com/Wu140360/qqwry-country-ip/releases/latest/download/review-queue.csv.gz) |
| `version.json` | 全部源的版本/指纹、优先级、CIDR 数、cn 与服务类别重叠统计、各文件 sha256；`source_matrix` 为结构化源元数据 | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/version.json) |
| `sources-agreement.md` / `agreement.json` | **数据库两两冲突矩阵（单表、维度仅标于左上角）+ 相对加权投票裁决版的正确率**（发布页正文主体 / 结构化数据） | [Release 固定链接](https://github.com/Wu140360/qqwry-country-ip/releases/latest/download/agreement.json) |

**加源会让产物变大，这是预期内的**。两源时代并集版 14.1 MB / 极简版 120 KB；核心 7 源并集为 **23.9 MB / 329 KB**（1,450,703 条 CIDR）；8 源全并集 24.4 MB，投票裁决版 21.6 MB。原因不是加脏数据，而是更多源把网段之间的碎片空隙补上、并纳入更多 IPv6 段：本地验证时，除 ip2region 外各源对 CN 的**独有** IPv4 地址只占自身 CN 段的 0.0%–2.2%，说明彼此高度一致，新增的主要是边界碎片和 IPv6 覆盖。极简版三百多 KB 对 mosdns 毫无压力。

`geoip_pipeline/interval.py` 的 `assert_exact_union()`：对**每个 tag × IPv4/IPv6** 逐一比对，要求"并集版地址集合"与"全部源并集地址集合"的排序不交叠区间列表完全相等，否则构建失败。既不会漏地址，也不会把段间空隙吞进去造成误判；`version.json` 的 `source_integrity` 记录了这条断言。`geoip_pipeline/stages/verify.py` 对裁决版则断言**国家 tag 之间零重叠**、服务 tag 一个不少。

## 多源聚合：血缘分组加权投票

并集版解决了"是否属于某集合"的布尔匹配，但代价是同一 IP 可以同时命中多个国家 tag。mosdns 按规则顺序匹配，这在意顺序依赖时是个坑。`geoip-resolved.dat` 现在用**加权投票**裁决出唯一国家。

### 为什么不是字典序优先级，也不是按 RIR 一致率加权

之前用「RIR 一致率降序 → 依次取第一个有标签的源」有两个问题，实测都能坐实：

1. **字典序优先级就是退化的权重** `(1, 0, 0, ...)`，第一个源吃满 100%，对单源偶发错判零容忍。而 8 个源一致率只在 90.18%~97.06% 之间、跨度不到 7pp，用这么窄的差去定"谁说了算"太脆弱——本地用 2019 年 RIR 快照时排序整个倒挂过（纯真 93.94% > MaxMind 92.08%），换成当日 RIR 才恢复正常。
2. **按 RIR 一致率排序或加权，本质是把整体判定锚向注册国**。RIR `cc` 是注册国而非物理位置，跨境 hosting / anycast 段所有源会一起错，把答案往这边拉是系统性偏差。

文章说"多源聚合 ≠ 简单投票"，针对的是**字段级分工**（国内省市、运营商、国外 ASN 各源不可替代，投票会串味）。这里所有源只提供同一个字段——ISO 国家码，恰好是投票适用的场景。

### 1. 按数据血缘分组，家族等权，组内均分

同源源重复计票是投票最大的坑，所以先分组：

| 家族 | 成员 | 家族权重 | 说明 |
| --- | --- | --- | --- |
| maxmind | `loyalsoldier`, `geolite2` | 1.0（各 0.5） | 同为 MaxMind GeoLite2 血缘 |
| sapics | `user_country`, `server_country` | 1.0（各 0.5） | 同为 RIR/BGP/geofeed 汇编 |
| cz88 | `qqwry` | 1.0 | 纯真 / CZ88 |
| dbip | `dbip` | 1.0 | DB-IP 商业库精简版 |
| ip2region | `ip2region` | 1.0 | 社区 + Issues + GPS/WIFI 定位，唯一带设备定位信号 |

**弃权**：`iptoasn`（ASN 注册国）与 RIR 基准同源，参与投票属循环论证——它对账拿到 95.55% 看似很高，其实是拿自己跟自己比。二者仍在全并集里扩大覆盖，但**不投票**，RIR 只在所有投票源都弃权时作最后兜底。5 个家族各 1 票，ip2region 的 CN 过度标注会被其它 4 票制衡。服务/特殊类别（`cloudflare`、`google`、`telegram`、`cn-without-bgp`、`private` 等 11 个）不参与国家裁决，原样保留多标签语义。

保留一个**弱化的、显式的**场景先验：国内段（纯真或 RIR 判 CN）给 cz88 家族权重 ×1.5，而不是把它强制置顶。这是写在源码里的可调常量（`DOMESTIC_BOOST`），不是数据推导的结论，`version.json` 里也记了。平票按 tag 字典序裁决，保证构建完全可复现。

需要显式锚向注册国时可加 `--weight-mode rir`（用一致率归一化当权重），但**默认与 CI 都用 `family`**。

### 2. 人工修正表优先级最高

[`corrections.txt`](corrections.txt) 按网段覆盖，专门处理"登记在 A 国、实际跑在 B 国"这种**多个源会一起错**的情况（投票救不回来）：

```
force,us,1.2.3.0/24,跨境 hosting：注册地 CN 实际跑在 US
remove,cn,203.0.113.0/24,人工核对后确认非境内
```

`force` 覆盖一切投票结果，`remove` 可从任意 tag（含服务 tag）剔除网段。改完提交，下次构建自动生效。

### 3. 不确定性显性化：待核对队列 + 胜出边际

只要源间国家判定不一致，该网段就进 `review-queue.csv`，字段含 `ip_version,start,end,voting_sources,weighted_labels,winner,scene,reason,margin`——`weighted_labels` 记下每票的 `源:标签:权重`，`margin` 是「最高票减次高票 / 总票权」。**边际比"是否不一致"更有信息量**：`margin < 0.26`（平票或接近平票）的段才最该人工核对，而 3:1 这类明显多数可以直接信。相邻且判定与边际相同的段已合并，Release 里提供 gzip 版。

### 4. RIR 基准降级为「只审计、不参与」

`accuracy.json` / `version.json` 仍给出每个源与 RIR 注册国的一致率，但**不再生成任何权重或优先级**，只是审计与横向参考。CI 用当日实时 RIR、20 万固定种子 IPv4 样本：

| 源 | 一致率 | 备注 |
| --- | --- | --- |
| `server_country` | **97.06%** | PDDL 日更，物理服务器侧 |
| `user_country` | 97.04% | PDDL 日更，终端用户侧 |
| `geolite2` | 94.82% | GeoLite2 官方转换，每周两次 |
| `loyalsoldier` | 94.74% | 与文章里 MaxMind 95.0% 吻合 |
| `dbip` | 91.89% | DB-IP Lite，月度 |
| `qqwry` | 91.01% | 与文章里纯真 90.1% 吻合 |
| `iptoasn` | 95.52% | **基准同源，虚高，弃权** |
| `ip2region` | 90.18% | 独立血缘，全场最低，靠家族等权不被放大 |

`accuracy.json` 同时给出投票版（`resolved`）与旧字典序优先级版（`priority`）的一致率，以及 `method_comparison`——**不含 RIR、纯粹比较两种方法输出差异**的采样结果：

| 裁决法 | RIR 一致率（审计，非目标） | 说明 |
| --- | --- | --- |
| `priority`（字典序） | 96.80% | 由"挑对 RIR 最准的源打头"生成，天然把这个指标刷高 |
| `resolved`（加权投票） | 94.30% | 不锚向注册国，容忍单源偶发错判 |

两者只在 **2.93%**（5051 / 172342 可比样本）的地址上给出不同国家，所以切换的影响面不大，但方向明确：**优先级版把整体数据往注册国拉，投票版不拉**。加入 ip2region 这张票后，投票版一致率从 94.51% 微降到 94.30%——它 90.18% 的准确度确实拉低了整体，但只占 5 票中的 1 票，属于「用少量独立信号换制衡」的正常代价。投票版不追求让 RIR 一致率最大化，这是设计目标而非缺陷；评价它请同时看边际分布与源间共识，别只盯一个锚定指标。

待核对队列线上为 859,337 段，其中 `margin < 0.26`（平票或接近平票）的 330,541 段最值得人工优先核对；其余多是 3:1 这类明显多数，可以直接信。

⚠️ RIR 的 `cc` 是**注册国**而非物理位置，跨境 hosting / anycast 会让所有源一起错；一致率的分母是「该源有国家标签且 RIR 也有标签」的样本，用途是**比较与量化**，不是绝对准确率。

### 5. 洗库链

CI 每天依次调用 `fetch-basics` → `check` → `fetch-full`（仅当变化）→ `build` → `verify` → 提交 → 发布：拉全源（2 个原库 + 5 个 sapics CSV × IPv4/IPv6 + ip2region 两份原始数据 + 五家 RIR delegated）→ 逐文件 sha256 校验 → 各源拆包为统一格式 → 抽样对账 → 核心并集版 + 全 8 源并集 + 投票裁决版 + 报告 → 校验。全自动，库只在服务端（Actions runner）一处更新，客户端只认下载链接。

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

- `.github/workflows/build.yml` 每天 UTC 19:23 跑 `pipeline.py` 的 9 步洗库链：先拉每日必拉的基准源，再用轻量探针检查全部上游（纯真 4 KiB Range 读 `build`、Loyalsoldier 76 字节 sha256sum、ip2region git blob sha、RIR 与 sapics 本地合并指纹），同时采集**每个源的最近更新时间**。全部没变就空跑。
- 任一变化即补拉全量 → 各源适配器拆包为统一格式 → `stages/merge.py` 并集去重（含全源并集等价断言）→ `stages/aggregate.py` 血缘加权投票 + RIR 审计对账 + 修正表 + 待核对队列 + 方法对比 → `stages/verify.py` 校验 protobuf / 互斥性 / sha256 → `stages/agreement.py` 计算**两两冲突量 + 相对裁决版正确率** → `stages/release_notes.py` 重建说明 → 提交小文件 → 用 `gh release edit --notes-file` **刷新 `latest` Release 发布页说明**。sapics 资产下载失败时自动退回其 git tag 镜像，并跳过缺失源而不是让构建挂掉。

### Release 发布页：两两冲突量 + 正确率

每次更新后发布页正文会重建，主体是两张核心表：

1. **每个数据库 vs 加权投票裁决版的正确率**：以 `geoip-resolved.dat` 为参考答案，逐源给出 `正确率 = 1 - 冲突 / 共同标注`、冲突地址数、覆盖率、投票权重，并把**最近更新时间**放在同一行。
2. **一张两两冲突矩阵（单表）**：行列头都是数据库名（与矩阵版一致），行 = 源 A × 版本（每源两行，源名 `rowspan=2`），列 = 源 B × 场景（每源两列，源名 `colspan=2`）。**四个维度的顺序只在左上角表头这一格写**（`行:上v4/下v6` / `列:左国内/右国外`）；除此之外**没有任何空占位格，表格内容不含空格字符**——下行由 `rowspan` 自动占位，不再放空的 `<th>`。每个数据单元格只显示一个数字「冲突率(冲突量)」。标准 HTML `<table>` 合并表头，**没有任何表格嵌套、字符画线，也不是一行一个源对**。冲突量单位与 M/G/T 缩放见下方口径。

旧版"源属性矩阵" `sources-matrix.md` 已下线，其结构化信息由 `version.json` 的 `source_matrix` 与 `agreement.json` 的 `source_meta` 承载。`agreement.json` 保存完整逐对数据（四维 `pairwise4`、全量 `pairwise`、`source_only` / `resolved_only`），`sources-agreement.md` 是正文表格的独立文件。

**口径与循环性警告**：`both` 是两源都有国家标签的地址，`conflict` 是其中标签不同的部分，由一条全局扫描线逐段统计（同地址代表标签取 `sorted(active)[0]`，与裁决阶段完全一致）。国内/国外以**裁决版国家标签**分段：`cn` 为国内、其它国家为国外，裁决版未标注国家的段不进入四维矩阵（但仍计入全量 pairwise 与第 1 节正确率）。⚠️ "正确率"是**与投票裁决结果的一致率，不是绝对地理准确率**——裁决由这些源投票产生，权重高、家族独苗的源天然更接近共识；它衡量"该源与共识的偏离程度"，用于横向比较与发现异常源。RIR 一致率则是另一套注册国口径的审计指标，两者不要混用。

各源上游没有统一的时间戳口径，所以按各自最可靠的信号取，并在矩阵下方逐条注明：

| 源 | 最近更新时间来源 |
| --- | --- |
| `qqwry` | ipdb 元数据 `build` 时间戳 |
| `loyalsoldier` | `release` 分支 `geoip.dat` 末次提交 |
| 5 个 sapics 库 | 滚动 `latest` Release 里对应 CSV 资产的 `updated_at`（`published_at` 停在首次发布，不代表数据新旧） |
| `ip2region` | 两份原始数据文件的末次提交 |
| `rir` | 当日拉取的 delegated 记录里 `status date` 最大值 |

取不到时显示 `n/a`，不影响构建。注意 RIR 一致率是注册国口径的**审计指标**，不是物理位置准确率，也不用于生成权重。
- 也可以到 Actions 页手动 `Run workflow`，勾选 `force` 无视时间戳强制重建。
- 构建与推送使用 Actions 自带的 `GITHUB_TOKEN`，仓库里**不需要、也不应存放任何个人访问令牌**。

## 仓库结构

每个数据库源的**拉取 + 拆包成统一格式**是一个独立适配器；合并、去重、裁决是独立阶段；根目录只有入口和产物。

```
qqwry-country-ip/
├── pipeline.py                     # 统一 CLI 入口
├── geoip_pipeline/
│   ├── model.py                    # 统一格式 Dataset / SourceSpec / private 段
│   ├── codec.py                    # v2ray protobuf dat 编解码
│   ├── interval.py                 # 区间合并、去重、并集等价断言
│   ├── fetch.py                    # curl 封装、镜像回退、sha256、轻量探针
│   ├── sources/                    # ← 每个源一个模块：probe / fetch / parse
│   │   ├── base.py                 # 适配器契约 + 统一格式 TSV 落盘
│   │   ├── qqwry.py                # 纯真 ipdb（二进制 trie）
│   │   ├── loyalsoldier.py         # Loyalsoldier geoip.dat（protobuf）
│   │   ├── sapics.py               # 5 个 CSV 库（同一 provider，5 条 spec）
│   │   ├── ip2region.py            # ip2region 原始 TXT（竖线分隔）
│   │   ├── rir.py                  # 五家 RIR delegated（基准，不进并集）
│   │   └── __init__.py             # REGISTRY：新增源只需加模块 + 一条 spec
│   └── stages/                     # ← 与源格式完全解耦
│       ├── merge.py                # 并集 + 去重 + version.json 基础元数据
│       ├── aggregate.py            # 血缘加权投票 + 对账 + 待核对队列
│       ├── verify.py               # protobuf / 互斥性 / cn.txt 自检
│       ├── agreement.py            # 两两冲突量 + 相对裁决版正确率（扫描线）
│       └── release_notes.py        # Release 说明（冲突矩阵 + 正确率 + 更新时间）
├── .github/workflows/build.yml     # 只调 pipeline.py，不散落 curl
└── 产物（dat / txt / json / sha256）
```

**统一格式**：`{tag: [(bits, start, end)]}`，`bits` 为 32 或 128，整数闭区间。所有上游特有格式（ipdb trie、dat protobuf、`start,end,cc` CSV、7 段竖线 TXT、RIR delegated）都必须在各自 `parse()` 里消失，下游阶段只认这一种结构。`Dataset.meta` 只放审计元数据，不参与计算。

缓存按 provider 分层，便于单独失效与缓存：

```
cache/
├── qqwry/          # qqwry.ipdb, qqwry-head.bin（4 KiB 探针）
├── loyalsoldier/   # ls-geoip.dat, ls.sha256sum
├── sapics/         # 10 份 CSV（+ 逐文件 .sha256）
├── ip2region/      # 113 MB 原始数据，按 git blob sha 单独缓存
├── rir/            # 5 份 delegated
├── normalized/     # 可选：统一格式 TSV.GZ 导出
├── probes.json          # 轻量探针结果，check 与 build 共用
└── upstream_times.json  # 各源最近更新时间 + 口径，供 Release 矩阵使用
```

**新增一个源**：在 `geoip_pipeline/sources/` 加一个模块，实现 `probe()` / `fetch()` / `parse()` / `last_updated()` 并在 `REGISTRY` 注册一条 `SourceSpec`（血缘家族、许可、更新频率、`role`、是否进核心并集、是否弃权）。合并、去重、裁决、对比矩阵与工作流都不用改。

## 校验

```bash
python3 pipeline.py verify --out .           # 一次性校验全部 dat + sha256
# 或单独手工核对
sha256sum -c SHA256SUMS                      # 仓库内的极简版与 cn.txt
sha256sum -c geoip.dat.sha256                # 从 Release 下载的并集版
python3 -c "from geoip_pipeline.stages.verify import verify; verify('geoip-resolved.dat')"
```

## 本地构建

只用 Python 标准库，无需 `pip install`。

```bash
python3 pipeline.py sources                      # 查看注册的 8 源 + 基准
python3 pipeline.py fetch-basics --cache cache   # RIR + 10 份 sapics CSV
python3 pipeline.py check --cache cache          # 轻量探针 + 指纹
python3 pipeline.py fetch-full --cache cache     # 变化时才拉 ipdb / dat / ip2region
python3 pipeline.py build --cache cache --out .  # 拆包 → 并集去重 → 投票裁决
python3 pipeline.py verify --out .
python3 pipeline.py agreement --cache cache --out .      # 两两冲突量 + 相对裁决版正确率
python3 pipeline.py release-notes --cache cache --out .  # Release 说明

# 可选：把每个源导出成统一格式 TSV.GZ，供审计或二次使用
python3 pipeline.py normalize --cache cache --out cache/normalized
```

`geoip_pipeline/sources/base.py` 的 `read_normalized()` 可以把这些 TSV 读回 `Dataset`。CI 主链不走落盘，直接在内存里用统一格式，避免多余的 89 MB I/O。

## 数据许可与署名

- 纯真侧 IP 地理数据的版权归原作者及纯真（CZ88.NET）所有；上游 `nmgliangwei/qqwry.ipdb`、`metowolf/qqwry.ipdb` 的相关授权同样适用。
- **This product includes GeoLite2 data created by MaxMind, available from [MaxMind](https://www.maxmind.com)**，遵循 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) 与 GeoLite2 EULA；并致谢 [Loyalsoldier/geoip](https://github.com/Loyalsoldier/geoip) 及 [gaoyifan/china-operator-ip](https://github.com/gaoyifan/china-operator-ip)。
- `dbip-country` 数据来源 [DB-IP](https://db-ip.com/)，遵循 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)：**IP Geolocation by DB-IP**。
- `user-country` / `server-country` / `iptoasn-country` 遵循 [PDDL 1.0](https://opendatacommons.org/licenses/pddl/1.0/)（公共领域贡献，无需署名），由 [sapics/ip-location-db](https://github.com/sapics/ip-location-db) 汇编 RIR/BGP/geofeed 等公开网络数据。
- [lionsoul2014/ip2region](https://github.com/lionsoul2014/ip2region) 原始数据与生成工具双许可 **Apache-2.0 OR MIT**；其数据由社区、`[Data_Updates]` Issues 及 GPS/WIFI 定位等合规自定义数据汇编。本仓库只取 ISO 国家码字段，不使用省市/ISP 信息。
- RIR `delegated` 统计数据的使用遵循各 RIR / NRO 的条款，仅作国家判定基准与兜底，不作为地理位置声明。
- 本仓库的合并产物属演绎作品，按其中限制最严格的 CC BY-SA 4.0 分发；脚本代码可自由使用，不主张任何数据权利，使用前请自行确认合规要求。
