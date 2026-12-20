#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""源 3–7：sapics/ip-location-db 的 5 个国家级 CSV 库（同一个 provider）。

原始格式：无表头 CSV `start,end,country_code`，每个库 IPv4/IPv6 各一份。
拆包：逐行解析为统一格式 Dataset。五个库共用 fetch 与 parse 实现，
但在 REGISTRY 里是五个独立 SourceSpec（各有血缘、许可、更新频率）。
"""
import csv
import ipaddress
import os
import sys

from ..fetch import curl, download, github_api
from ..model import Dataset, SourceSpec

REPO = 'https://github.com/sapics/ip-location-db'
LATEST = REPO + '/releases/download/latest'
CHECKSUM = REPO + '/releases/download/checksum'
TAG_MIRROR = 'https://cdn.jsdelivr.net/gh/sapics/ip-location-db@latest'
UPDATES = LATEST

# name -> (release asset stem, license, update, description, family)
SPECS = {
    'user_country':   ('user-country',    'PDDL 1.0', 'daily',
                       'RIR/BGP/geofeed 汇编，终端用户所在国', 'sapics'),
    'server_country': ('server-country',  'PDDL 1.0', 'daily',
                       '物理服务器/中继点所在国', 'sapics'),
    'geolite2':       ('geolite2-country', 'CC BY-SA 4.0 (MaxMind)', 'twice weekly',
                       'MaxMind GeoLite2 Country 官方转换', 'maxmind'),
    'dbip':           ('dbip-country',    'CC BY 4.0 (DB-IP)', 'monthly',
                       'DB-IP IP-to-Country Lite 商业库精简版', 'dbip'),
    'iptoasn':        ('iptoasn-country', 'PDDL 1.0', 'daily',
                       'IPtoASN 的 ASN 注册国', 'asn-registry'),
}
BENCHMARK_ALIGNED = {'iptoasn'}   # 与 RIR 基准同源，投票弃权


def specs():
    return {
        name: SourceSpec(name=name, family=fam,
                         role='core', license=lic, update=freq,
                         description=desc,
                         lineage='sapics/ip-location-db 汇编',
                         repo=REPO, provider='sapics',
                         abstain=name in BENCHMARK_ALIGNED)
        for name, (stem, lic, freq, desc, fam) in SPECS.items()
    }


def asset_list():
    """10 个 release 资产。"""
    return ['%s-%s.csv' % (stem, v)
            for stem, _, _, _, _ in SPECS.values()
            for v in ('ipv4', 'ipv6')]


def probe(cache_dir):
    return {}


def fetch(cache_dir, probe=None):
    """下载 10 个 CSV + 逐文件 sha256 校验；失败退回 git tag 镜像。"""
    os.makedirs(cache_dir, exist_ok=True)
    out = []
    for stem, _, _, _, _ in SPECS.values():
        for v in ('ipv4', 'ipv6'):
            f = '%s-%s.csv' % (stem, v)
            path = os.path.join(cache_dir, f)
            sum_path = path + '.sha256'
            try:
                download(LATEST + '/' + f, path, timeout=600)
                curl(CHECKSUM + '/' + f + '.sha256', sum_path, timeout=120)
                expected = open(sum_path).read().split()[0]
                from ..fetch import verify_file
                verify_file(path, expected)
            except Exception as e:                # noqa: BLE001
                print('[sapics] %s release asset unavailable (%s), git-tag mirror'
                      % (f, e), file=sys.stderr)
                if os.path.exists(sum_path):
                    os.remove(sum_path)
                try:
                    download(TAG_MIRROR + '/' + stem + '/' + f, path, timeout=600)
                except Exception as e2:          # noqa: BLE001
                    print('::warning::%s unavailable from both sources, skipping' % f,
                          file=sys.stderr)
                    if os.path.exists(path):
                        os.remove(path)
                    continue
            out.append(path)
    return out


def _ip_to_int(text, bits):
    text = text.strip()
    if ':' in text or '.' in text:
        a = ipaddress.ip_address(text)
        if (a.version == 4) != (bits == 32):
            return None
        return int(a)
    try:
        v = int(text)
    except ValueError:
        return None
    return v if 0 <= v < (1 << bits) else None


def last_updated(cache_dir, probes=None, token=None):
    """rolling `latest` 里 10 个 CSV 资产的 updated_at，按库分组。

    滚动 Release 的 published_at 停在首次创建时间，不代表数据新旧；
    只有资产自身的 updated_at 才是每个库真正的更新时间。
    """
    try:
        rel = github_api('repos/sapics/ip-location-db/releases/tags/latest', token)
        stamps = {a['name']: a['updated_at'] for a in rel['assets']}
        per = {}
        for name, (stem, _, _, _, _) in SPECS.items():
            got = [stamps[f] for f in ('%s-ipv4.csv' % stem, '%s-ipv6.csv' % stem)
                   if f in stamps]
            if got:
                per[name] = {'iso': max(got),
                             'basis': 'rolling latest 资产 updated_at'}
        return {'per_source': per,
                'iso': max(x['iso'] for x in per.values()) if per else None,
                'basis': 'rolling latest 资产 updated_at'}
    except Exception:                              # noqa: BLE001
        return None


def parse_csv(path, valid_cc=None):
    """Yield (cc_lower, bits, start, end). Skips non-ISO cc and bad rows."""
    skipped = 0
    with open(path, 'r', encoding='utf-8', errors='replace', newline='') as f:
        for row in csv.reader(f):
            if len(row) < 3:
                continue
            cc = row[2].strip().lower()
            if len(cc) != 2 or not cc.isalpha():
                skipped += 1
                continue
            if valid_cc is not None and cc not in valid_cc:
                skipped += 1
                continue
            if ':' in row[0]:
                bits = 128
            elif '.' in row[0]:
                bits = 32
            else:
                bits = 32 if (row[0].strip().isdigit() and
                              int(row[0]) < (1 << 32)) else 128
            s = _ip_to_int(row[0], bits)
            e = _ip_to_int(row[1], bits)
            if s is None or e is None or s > e or e >= (1 << bits):
                skipped += 1
                continue
            yield cc, bits, s, e
    if skipped:
        print('[sapics] %s: skipped %d non-ISO/invalid rows'
              % (os.path.basename(path), skipped), file=sys.stderr)


def parse(cache_dir, valid_cc=None, verbose=True):
    """Return {name: Dataset}。缺文件的库直接跳过，部分目录也能构建。"""
    out = {}
    for name, (stem, lic, freq, desc, fam) in SPECS.items():
        d = Dataset(name=name, family=fam, license=lic, update=freq,
                    description=desc, files=[])
        for version, bits in (('ipv4', 32), ('ipv6', 128)):
            fn = '%s-%s.csv' % (stem, version)
            path = os.path.join(cache_dir, fn)
            if not os.path.exists(path):
                continue
            for cc, b, s, e in parse_csv(path, valid_cc=valid_cc):
                assert b == bits, '%s: mixed IP version' % fn
                d.setdefault(cc, []).append((bits, s, e))
            d.meta['files'].append(fn)
        if not d:
            if verbose:
                print('[sapics] %-16s MISSING (skipped)' % name, file=sys.stderr)
            continue
        out[name] = d
        if verbose:
            print('[sapics] %-16s %8d rows / %3d tags  (%s)'
                  % (name, d.rows, len(d), ', '.join(d.meta['files'])),
                  file=sys.stderr)
    return out
