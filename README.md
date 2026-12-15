# qqwry-country-ip

给 mosdns 用的国家级 GeoIP 库：**两源并集 + 多源聚合裁决**，IPv4 / IPv6 都有，输出 mosdns 直接加载的 v2ray `geoip.dat`。

| 源 | 内容 | 更新 |
| --- | --- | --- |
| [nmgliangwei/qqwry.ipdb](https://github.com/nmgliangwei/qqwry.ipdb) | 纯真数据库 IPIP.net 格式版，只取 `country_code`（ISO 国家码），丢掉省/市/区县/运营商/拥有者域名 | 跟随纯真官网，每周 |
| [Loyalsoldier/geoip](https://github.com/Loyalsoldier/geoip) `geoip.dat` | MaxMind GeoLite2 国家段 + 中国大陆运营商 IP + `cloudflare` / `google` / `telegram` 等服务与 CDN 类别 | 每周四自动构建 |
| 五家 RIR `delegated` 注册库 | **权威基准 + 兜底**，不是第三个"投票源"。AFRINIC / APNIC / ARIN / LACNIC / RIPE NCC 的 `allocated`/`assigned` 记录 | 洗库链每日拉取 |

聚合方法论参考《[踩坑记：免费 IP 归属地接口被限流后，我们自建了一个多源聚合查询服务](https://bbs.7ehl.com/thread-34-1-2.html#1)》：**多源"聚合"不等于投票**，而是「分场景取信 + 权威兜底 + 人工修正表 + 不确定性显性化 + 洗库链」。

## 三种产物，三种语义

| 文件 | 大小 | 语义 | 下载 |
| --- | --- | --- | --- |
| `geoip-only-cn-private.dat` | ~120 KB | **推荐**：`cn` + `private`，两源并集。直接替换 mosdns 自带 geoip.dat，`provider:geoip:cn` 一行都不用改 | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/geoip-only-cn-private.dat) · [jsDelivr 国内加速](https://cdn.jsdelivr.net/gh/Wu140360/qqwry-country-ip@main/geoip-only-cn-private.dat) |
| `geoip.dat` | ~14 MB | **并集版**：同名 tag 取两源并集，重叠/相邻网段归并去重。261 个 tag（250 国家 + 11 服务/特殊类别），949,699 条 CIDR | [Release 固定链接](https://github.com/Wu140360/qqwry-country-ip/releases/latest/download/geoip.dat) |
| `geoip-resolved.dat` | ~16 MB | **裁决版**：国家 tag 互斥（同一 IP 只属于一个国家），服务 tag 原样保留。适合"按具体国家分流"且在意规则顺序依赖的场景 | [Release 固定链接](https://github.com/Wu140360/qqwry-country-ip/releases/latest/download/geoip-resolved.dat) |
| `cn.txt` | ~136 KB | 并集版的 CN CIDR 纯文本，给 `ip_set` 或其它工具 | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/cn.txt) |
| `accuracy.json` | ~1 KB | RIR 权威基准抽样对账报告（各源一致率） | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/accuracy.json) |
| `review-queue.csv.gz` | ~3 MB | 待核对队列：多源国家判定不一致的 32.5 万段 | [Release 固定链接](https://github.com/Wu140360/qqwry-country-ip/releases/latest/download/review-queue.csv.gz) |
| `version.json` | — | 三个源的版本/指纹、聚合规则、CIDR 数、cn 与服务类别重叠统计、各文件 sha256 | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/version.json) |

**并集版为什么反而比 Loyalsoldier 单源（16.6 MB）小**：不是删东西，是纯真填补了 Loyalsoldier 区间之间的碎片空隙，并集连成更大的连续块，可以用更少、更粗的 CIDR 表示同样的地址集合。以 `us` IPv4 为例：原版 131,615 条 CIDR，纯真 `us` 有 48,450 个区间，并集后只剩 42,410 个连续区间，拆成 91,669 条 CIDR。少掉的 123,006 条 CIDR 里 111,725 条是 IPv6（每条约 21 字节），光这项就省约 2.35 MB。

`merge.py` 内置 `assert_exact_union()`：对**每个 tag × IPv4/IPv6** 逐一比对，要求"并集版地址集合"与"两源并集地址集合"的排序不交叠区间列表完全相等，否则构建失败。既不会漏地址，也不会把段间空隙吞进去造成误判；`version.json` 的 `source_integrity` 记录了这条断言。`verify.py` 对裁决版则断言**国家 tag 之间零重叠**。

## 多源聚合（非投票）

并集版解决了"是否属于某集合"的布尔匹配，但代价是同一 IP 可以同时命中多个国家 tag（实测 2.287 亿个 IPv4 地址，占全空间 5.33%；两源共有部分中 6.37% 国别判定不一致）。mosdns 按规则顺序匹配，这在意顺序依赖时是个坑。`geoip-resolved.dat` 按文章的方法处理：

**1. 分场景取信（写死优先次序）**

| 场景 | 判定 | 优先级 |
| --- | --- | --- |
| 国内 | 纯真或 RIR 判为 `cn` | 纯真 → MaxMind(Loyalsoldier) → RIR |
| 国外 | 其余 | MaxMind(Loyalsoldier) → 纯真 → RIR |
| 兜底 | 两源都不覆盖 | RIR 注册国 |

服务/特殊类别（`cloudflare`、`google`、`telegram`、`cn-without-bgp`、`private` 等 11 个）**不参与国家裁决**，原样保留 dat 的多标签语义。RIR 只贡献其它两源已有的 ISO 国家码，白名单外的 `eu`/`ap` 等非国家码会被丢弃。

**2. 人工修正表优先级最高**

[`corrections.txt`](corrections.txt) 按网段覆盖，专门处理"登记在 A 国、实际跑在 B 国"这种**多个源会一起错**的情况（投票救不回来）：

```
force,us,1.2.3.0/24,跨境 hosting：注册地 CN 实际跑在 US
remove,cn,203.0.113.0/24,人工核对后确认非境内
```

`force` 覆盖一切优先级，`remove` 可从任意 tag（含服务 tag）剔除网段。改完提交，下次构建自动生效。

**3. 不确定性显性化：待核对队列**

只要纯真与 MaxMind 的国家判定不一致，该网段就进 `review-queue.csv`，字段含 `ip_version,start,end,qqwry,maxmind,rir,winner,scene,reason`——把"不确定"摆出来，由人采纳或忽略，而不是硬编一个答案糊弄过去。相邻且判定相同的段已合并，Release 里提供 gzip 版。

**4. RIR 权威基准做量化对账**

抽 20 万个 IPv4（固定种子）与 RIR 注册国比对，`accuracy.json` / `version.json` 给出一致率。CI 用当日实时 RIR 数据的结果，与文章结论高度吻合：

| 源 | 可比样本 | 一致率 | 文章中的对照 |
| --- | --- | --- | --- |
| 纯真 qqwry.ipdb | 169,908 | 91.07% | 纯真 90.1% / ip2region 91.6% |
| MaxMind (Loyalsoldier) | 168,467 | **94.74%** | MaxMind 95.0% |
| 裁决版（场景优先级） | 171,585 | 94.66% | 三源合并后 95.0% |

一个实测得到的教训，正好印证文章"用权威基准做量化对账"的必要性：**基准必须新鲜**。本地开发时用 jsDelivr 上的 2019 年 RIR 快照，算出来是纯真 93.94% > MaxMind 92.08%（排序倒挂）；换成 CI 拉取的当日 RIR 后恢复为 MaxMind > 纯真。陈旧基准会把结论带偏，`version.json` 的 `aggregation.rir_snapshot` 与 `rir_fingerprint` 就是用来显性化这一点的，洗库链把 RIR 指纹也纳入了"是否重建"的判断。

⚠️ 仍需注意：RIR 的 `cc` 是**注册国**而非物理位置，跨境 hosting / anycast 会让所有源一起错；文章的纯真是原版 qqwry 文本解析，这里是 nmgliangwei 整理出的 ISO `country_code`。一致率的分母是「该源有国家标签且 RIR 也有标签」的样本，用途是**比较与量化**，不是绝对准确率。

**5. 洗库链**

CI 每天定时拉全源（两个 IP 库 + 五家 RIR delegated）→ 抽样对账 → 并集版 + 裁决版 + 报告 → 校验 → 提交 → 发布。全自动，库只在服务端（Actions runner）一处更新，客户端只认下载链接。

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

需要按具体国家分流（`provider:geoip:jp`）或用 `provider:geoip:cloudflare` / `provider:geoip:telegram` 这类服务类别时，改用 Release 里的 `geoip.dat`；若在意"同一 IP 同时命中多个国家 tag"导致的规则顺序依赖，改用 `geoip-resolved.dat`。三者 tag 名称完全一致，切换只改 `file` 路径。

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

- **CN 段更全**：自带库通常是 `geoip-only-cn-private.dat`（MaxMind + 运营商 IP）；这里再并上纯真的 CN 段并按区间归并去重，漏判国内 IP 的概率更低。
- **粒度只有国家**（纯真侧）：没有省、市、ASN 类别；但 Loyalsoldier 侧的服务/CDN 类别、中国大陆 `cn-without-bgp` 类别都保留了。
- **`private` 是并集**：RFC 标准特殊用途网段 + Loyalsoldier 的 `PRIVATE`；上游纯真标注的"保留地址/未分配地址"海量 IPv6 碎片不收录，这是极简版能压到 120 KB 的关键。
- **多标签重叠**（并集版）：dat 格式允许同一 IP 属于多个 tag（Loyalsoldier 原版也如此，如 1.1.1.1 同属 `au` 和 `cloudflare`）。`version.json` 的 `cn_overlap_with_service_tags` 记录了 `cn` 与服务类别的重叠，主要是 `cn-without-bgp`（本来就是 CN 子集）；其余 CDN 类别与 `cn` 仅少量 IPv4 地址和个别 IPv6 /64 重叠，按配置里的规则顺序匹配即可。裁决版消除的是**国家 tag 之间**的重叠，服务 tag 仍可重叠。

## 自动更新

- `.github/workflows/build.yml` 每天 UTC 19:23 检查三个上游：纯真用 4 KiB 的 HTTP Range 读 ipdb 元数据 `build` 时间戳，Loyalsoldier 用 76 字节的 `geoip.dat.sha256sum`，RIR 用五份 delegated 的合并指纹。三者都没变就空跑。
- 任一变化即下载全量 → `merge.py` 并集去重（含并集等价断言）→ `aggregate.py` 优先级裁决 + RIR 对账 + 修正表 + 待核对队列 → `verify.py` 校验 protobuf / 互斥性 / sha256 → 提交小文件 → 刷新 `latest` Release。
- 也可以到 Actions 页手动 `Run workflow`，勾选 `force` 无视时间戳强制重建。
- 构建与推送使用 Actions 自带的 `GITHUB_TOKEN`，仓库里**不需要、也不应存放任何个人访问令牌**。

## 校验

```bash
sha256sum -c SHA256SUMS                      # 仓库内的极简版与 cn.txt
sha256sum -c geoip.dat.sha256                # 从 Release 下载的并集版
sha256sum -c geoip-resolved.dat.sha256       # 从 Release 下载的裁决版
python3 verify.py geoip.dat                  # 纯标准库，无需 pip install
python3 verify.py geoip-resolved.dat         # 额外断言国家 tag 互斥
```

## 本地构建

```bash
curl -fsSL -o qqwry.ipdb https://raw.githubusercontent.com/nmgliangwei/qqwry.ipdb/main/qqwry.ipdb
curl -fsSL -o ls-geoip.dat https://cdn.jsdelivr.net/gh/Loyalsoldier/geoip@release/geoip.dat
# 五份 RIR delegated 放进 rir/（见工作流里的 URL）
python3 merge.py --qqwry qqwry.ipdb --loyalsoldier ls-geoip.dat --out .
python3 aggregate.py --qqwry qqwry.ipdb --loyalsoldier ls-geoip.dat --rir-dir rir --out .
python3 verify.py geoip.dat && python3 verify.py geoip-resolved.dat
```

`build.py` / `merge.py` / `aggregate.py` / `rir.py` / `verify.py` 只用 Python 标准库。只想用纯真单源时：`python3 build.py --input qqwry.ipdb --out .`。

## 数据许可与署名

- 纯真侧 IP 地理数据的版权归原作者及纯真（CZ88.NET）所有；上游 `nmgliangwei/qqwry.ipdb`、`metowolf/qqwry.ipdb` 的相关授权同样适用。
- Loyalsoldier 侧数据基于 MaxMind GeoLite2，遵循 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)；**This product includes GeoLite2 data created by MaxMind, available from [MaxMind](https://www.maxmind.com)**，并致谢 [Loyalsoldier/geoip](https://github.com/Loyalsoldier/geoip) 及 [gaoyifan/china-operator-ip](https://github.com/gaoyifan/china-operator-ip)。本仓库的合并产物属演绎作品，同样按 CC BY-SA 4.0 分发。
- RIR `delegated` 统计数据的使用遵循各 RIR / NRO 的条款，仅作国家判定基准与兜底，不作为地理位置声明。
- 本仓库脚本代码可自由使用；不主张任何数据权利，使用前请自行确认合规要求。
