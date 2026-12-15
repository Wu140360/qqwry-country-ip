# qqwry-country-ip

把 [nmgliangwei/qqwry.ipdb](https://github.com/nmgliangwei/qqwry.ipdb)（纯真数据库 IPIP.net 格式版，IPv4 + IPv6）**只保留国家**后转成 mosdns 可直接加载的 `geoip.dat`。去掉省 / 市 / 区县 / 运营商 / 拥有者域名，去掉"未分配地址""北美地区"这类无 ISO 国家码的记录，并把相邻同国家网段合并成最小 CIDR 集。

跟随上游自动更新：每天用 4 KiB 的 HTTP Range 请求读取上游元数据里的 `build` 时间戳，只有上游真的更新了才下载全量库重新构建、提交并刷新 `latest` Release。上游每周同步一次纯真数据。

## 产物

| 文件 | 大小 | 内容 | 下载 |
| --- | --- | --- | --- |
| `geoip-only-cn-private.dat` | ~117 KB | **推荐**：只有 `cn` 和 `private` 两个 tag，IPv4 + IPv6。直接替换 mosdns 自带 geoip.dat，配置一行都不用改 | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/geoip-only-cn-private.dat) · [jsDelivr 国内加速](https://cdn.jsdelivr.net/gh/Wu140360/qqwry-country-ip@main/geoip-only-cn-private.dat) |
| `geoip.dat` | ~8.4 MB | 全量 229 个国家/地区 tag（`cn` / `jp` / `us` …）+ `private`，需要按具体国家分流时用 | [Release 固定链接](https://github.com/Wu140360/qqwry-country-ip/releases/latest/download/geoip.dat) |
| `cn.txt` | ~133 KB | 纯文本 CN CIDR 列表，给 mosdns `ip_set` 或其它工具用 | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/cn.txt) |
| `version.json` | — | 上游 build 时间、国家数、CIDR 数、各文件 sha256 | [raw](https://raw.githubusercontent.com/Wu140360/qqwry-country-ip/main/version.json) |

上游 `qqwry.ipdb` 约 41.8 MB；全量国家版压到约 8.4 MB（1/5），极简分流版压到约 117 KB（1/350）。

格式：v2ray / mosdns 的 `GeoIPList` protobuf（`CIDR{bytes ip=1; uint32 prefix=2}`、`GeoIP{string country_code=1; repeated CIDR cidr=2}`），`country_code` 为小写 ISO 3166-1 两位码，IPv4 条目 4 字节、IPv6 条目 16 字节。已用真实 protobuf 解码器校验，并抽样比对上游 ipdb 查询结果（CN 800 个样本、非 CN 1528 个样本，零误差）。

## 在 mosdns 里替换自带 geoip

把 `geoip-only-cn-private.dat` 放到 mosdns 的数据目录，指向它即可。原来配置里写的 `provider:geoip:cn` / `provider:geoip:private` 完全不用改：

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

如果你的分流需要按国家区分（例如 `provider:geoip:jp`），改用 Release 里的全量 `geoip.dat`。

> 替换前先确认配置里只用到 `provider:geoip:cn` 和 `provider:geoip:private`。极简版不含 `telegram`、`cloudflare` 等 ASN / 服务类别 tag；全量版也只有国家 tag，如果配置里用到了这类类别，需要另外补一份对应的规则文件。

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

- **数据源不同**：自带库多基于 MaxMind GeoLite2 + 各类社区列表；这里用纯真（经 nmgliangwei/qqwry.ipdb 整理为 IPDB 格式），对中国 IP 段的覆盖口径更贴近国内运营商实际情况。
- **粒度只有国家**：没有省、市、ASN、云厂商等 tag，也没有 `geolocation-!cn` 之类派生类别。
- **`private` 用 RFC 标准特殊用途网段**（10/8、172.16/12、192.168/16、fc00::/7、fe80::/10 等），不收录上游标注为"保留地址 / 未分配地址"的海量 IPv6 碎片，这是体积能压到 117 KB 的关键；上游中无 ISO 国家码的区域泛化标签直接丢弃。

## 自动更新

- `.github/workflows/build.yml` 每天 UTC 19:23 检查一次，无变化时空跑（只下载 4 KiB）；上游更新时下载全量 ipdb → `build.py` 构建 → `verify.py` 校验 protobuf 与 sha256 → 提交小文件 → 刷新 `latest` Release。
- 也可以到 Actions 页手动 `Run workflow`，勾选 `force` 可无视时间戳强制重建。
- 构建与推送使用 Actions 自带的 `GITHUB_TOKEN`，仓库里**不需要、也不应存放任何个人访问令牌**。

## 校验

```bash
sha256sum -c SHA256SUMS                    # 仓库内的极简版与 cn.txt
sha256sum -c geoip.dat.sha256              # 从 Release 下载的 geoip.dat
python3 verify.py geoip.dat                # 需 pip install protobuf
```

## 本地构建

```bash
curl -fsSL -o qqwry.ipdb https://raw.githubusercontent.com/nmgliangwei/qqwry.ipdb/main/qqwry.ipdb
python3 build.py --input qqwry.ipdb --out .
```

`build.py` 只用 Python 标准库。

## 数据许可

IP 地理数据的版权归原作者及纯真（CZ88.NET）所有；上游仓库 `nmgliangwei/qqwry.ipdb` 及其上游 `metowolf/qqwry.ipdb` 的相关授权同样适用。本仓库仅做格式转换与字段裁剪，不主张数据权利，使用前请自行确认合规要求。代码脚本部分可自由使用。
