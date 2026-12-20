#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""基准源：五家 RIR 的 delegated 统计（不是 IP 地理位置源）。

原始格式：
    registry|cc|type|start|value|date|status[|opaque-id]
    ipv4 -> start 为首个地址，value 为地址数
    ipv6 -> start 为前缀，value 为前缀长度
仅保留 allocated / assigned。cc 是**注册国**而非物理位置。

role=benchmark：不进任何并集版，只做对账审计与裁决最后兜底。
"""
import collections
import ipaddress
import os
import sys

from ..fetch import download
from ..model import Dataset, SourceSpec

SPEC = SourceSpec(
    name='rir', family='registry', role='benchmark',
    license='各 RIR / NRO 条款', update='daily',
    description='五家 RIR delegated（allocated/assigned），注册国口径',
    lineage='RIR 注册统计',
    repo='https://www.nro.net/about/rirs/statistics/',
    in_core_union=False, abstain=True,
)

MIRROR = 'https://cdn.jsdelivr.net/gh/ExodusVPN/ip-db@master/data'
FILES = {
    'delegated-apnic-latest': 'https://ftp.apnic.net/pub/stats/apnic/delegated-apnic-latest',
    'delegated-ripencc-latest': 'https://ftp.ripe.net/pub/stats/ripencc/delegated-ripencc-latest',
    'delegated-arin-extended-latest': 'https://ftp.arin.net/pub/stats/arin/delegated-arin-extended-latest',
    'delegated-lacnic-latest': 'https://ftp.lacnic.net/pub/stats/lacnic/delegated-lacnic-latest',
    'delegated-afrinic-latest': 'https://ftp.afrinic.net/pub/stats/afrinic/delegated-afrinic-latest',
}
VALID = {'allocated', 'assigned'}


def probe(cache_dir):
    return {}


def fetch(cache_dir, probe=None):
    os.makedirs(cache_dir, exist_ok=True)
    out = []
    for name, url in FILES.items():
        try:
            out.append(download([url], os.path.join(cache_dir, name), timeout=300, retry=2))
        except Exception as e:                # noqa: BLE001
            print('[rir] official fetch failed for %s (%s), using jsDelivr mirror'
                  % (name, e), file=sys.stderr)
            out.append(download([MIRROR + '/' + name],
                                os.path.join(cache_dir, name), timeout=300))
    return out


def parse_file(path):
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        for line in f:
            if not line or line[0] in '#%' or '|' not in line:
                continue
            p = line.rstrip('\n').split('|')
            if len(p) < 7 or p[2] not in ('ipv4', 'ipv6') or p[6] not in VALID:
                continue
            cc = p[1].strip().lower()
            if len(cc) != 2 or not cc.isalpha():
                continue
            try:
                if p[2] == 'ipv4':
                    bits = 32
                    start = int(ipaddress.IPv4Address(p[3]))
                    size = int(p[4])
                    if size <= 0 or size > (1 << 32):
                        continue
                else:
                    bits = 128
                    prefix = int(p[4])
                    if not (0 <= prefix <= 128):
                        continue
                    start = int(ipaddress.IPv6Address(p[3])) >> (128 - prefix) << (128 - prefix)
                    size = 1 << (128 - prefix)
                end = start + size - 1
                if end >= (1 << bits):
                    continue
            except (ValueError, ipaddress.AddressValueError):
                continue
            yield cc, bits, start, end


def last_updated(cache_dir, probes=None, token=None):
    """delegated 记录里 status date 的最大值（YYYYMMDD → 日期）。

    这是注册统计记录自身的日期，不是文件下载时间；五家 RIR 各自更新节奏不同，
    取最大值代表基准整体的最新覆盖。
    """
    import re
    dates = []
    names = sorted(f for f in os.listdir(cache_dir)
                   if f.startswith('delegated-') and not f.endswith(('.md5', '.txt')))
    for name in names:
        for line in open(os.path.join(cache_dir, name),
                         encoding='utf-8', errors='replace'):
            p = line.rstrip('\n').split('|')
            if len(p) >= 7 and p[2] in ('ipv4', 'ipv6') and p[6] in VALID \
                    and re.fullmatch(r'\d{8}', p[5] or ''):
                dates.append(p[5])
    if not dates:
        return None
    d = max(dates)
    return {'iso': '%s-%s-%s' % (d[:4], d[4:6], d[6:8]),
            'basis': 'delegated 记录 status date 最大值'}


def parse(cache_dir, valid_cc=None, verbose=True):
    out = Dataset(name=SPEC.name, family=SPEC.family, files=[])
    skipped = collections.Counter()
    names = sorted(f for f in os.listdir(cache_dir)
                   if f.startswith('delegated-') and not f.endswith(('.md5', '.txt')))
    for name in names:
        n = 0
        for cc, bits, s, e in parse_file(os.path.join(cache_dir, name)):
            if valid_cc is not None and cc not in valid_cc:
                skipped[cc] += 1
                continue
            out.setdefault(cc, []).append((bits, s, e))
            n += 1
        out.meta['files'].append(name)
        if verbose:
            print('[rir] %-38s %8d records' % (name, n), file=sys.stderr)
    if skipped and verbose:
        print('[rir] skipped non-ISO cc: %s' % dict(skipped), file=sys.stderr)
    return out
