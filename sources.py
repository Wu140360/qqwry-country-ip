#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Additional country-level IP sources from sapics/ip-location-db.

All five databases share one standard CSV format (no header):

    ip_range_start, ip_range_end, country_code

e.g.  1.0.0.0,1.0.0.255,AU
      2001:200::,2001:200:ffff:ffff:ffff:ffff:ffff:ffff,JP

They are published as rolling `latest` Release assets, updated far more often
than the two original sources, and under clearly redistributable licenses:

    user-country     PDDL (public domain)   Daily         RIR/BGP/geofeed 汇编
    server-country   PDDL                   Daily         物理服务器/中继点
    geolite2-country CC BY-SA 4.0 (MaxMind) Twice weekly  原版 GeoLite2 转换
    dbip-country     CC BY 4.0 (DB-IP)      Monthly       商业库精简版
    iptoasn-country  PDDL                   Daily         ASN 注册国

Why use this aggregator instead of each upstream directly: one format, one
rolling URL, checksums for every asset, and no account / license key needed in
CI. GeoLite2 and DB-IP data are still attributed to their original owners.
"""
import csv
import ipaddress
import os
import sys

# name -> (release asset stem, license, update frequency, description)
SPECS = {
    'user_country':    ('user-country',    'PDDL 1.0',           'daily',
                        'RIR/BGP/geofeed 汇编，终端用户所在国'),
    'server_country':  ('server-country',  'PDDL 1.0',           'daily',
                        '物理服务器/中继点所在国'),
    'geolite2':        ('geolite2-country','CC BY-SA 4.0 (MaxMind)', 'twice weekly',
                        'MaxMind GeoLite2 Country 官方转换'),
    'dbip':            ('dbip-country',    'CC BY 4.0 (DB-IP)',  'monthly',
                        'DB-IP IP-to-Country Lite 商业库精简版'),
    'iptoasn':         ('iptoasn-country', 'PDDL 1.0',           'daily',
                        'IPtoASN 的 ASN 注册国'),
}

UPDATES = 'https://github.com/sapics/ip-location-db/releases/download/latest'
CHECKSUMS = 'https://github.com/sapics/ip-location-db/releases/download/checksum'

# 与 RIR 权威基准同源（由 ASN 注册信息推国家），对账一致率会虚高，
# 属于循环论证，不能据此排到优先级最前。仍并入并集扩大覆盖面，裁决时降级。
BENCHMARK_ALIGNED = {'iptoasn'}


def ip_to_int(text, bits):
    text = text.strip()
    if ':' in text or '.' in text:
        a = ipaddress.ip_address(text)
        if (a.version == 4) != (bits == 32):
            return None
        return int(a)
    # -num.csv 数值格式也顺带支持
    try:
        v = int(text)
    except ValueError:
        return None
    return v if 0 <= v < (1 << bits) else None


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
            # 由起始地址判断 IP 版本，避免为每行做两次地址族推断
            if ':' in row[0]:
                bits = 128
            elif '.' in row[0]:
                bits = 32
            else:
                bits = 32 if (row[0].strip().isdigit() and
                              int(row[0]) < (1 << 32)) else 128
            s = ip_to_int(row[0], bits)
            e = ip_to_int(row[1], bits)
            if s is None or e is None or s > e or e >= (1 << bits):
                skipped += 1
                continue
            yield cc, bits, s, e
    if skipped:
        print('[sources] %s: skipped %d non-ISO/invalid rows'
              % (os.path.basename(path), skipped), file=sys.stderr)


def load_dir(d, valid_cc=None, verbose=True):
    """Load all `<name>-ipv4.csv` / `<name>-ipv6.csv` in d.

    Returns ({src: {tag: [(bits,s,e)]}}, info_dict). Missing files are simply
    skipped so a partially populated directory still builds.
    """
    out, info = {}, {}
    for src, (stem, lic, freq, desc) in SPECS.items():
        by_tag = {}
        files = []
        n = 0
        for version, bits in (('ipv4', 32), ('ipv6', 128)):
            name = '%s-%s.csv' % (stem, version)
            path = os.path.join(d, name)
            if not os.path.exists(path):
                continue
            for cc, b, s, e in parse_csv(path, valid_cc=valid_cc):
                assert b == bits, '%s: mixed IP version' % name
                by_tag.setdefault(cc, []).append((bits, s, e))
                n += 1
            files.append(name)
        if not by_tag:
            if verbose:
                print('[sources] %-16s MISSING (skipped)' % src, file=sys.stderr)
            continue
        out[src] = by_tag
        info[src] = {'stem': stem, 'license': lic, 'update': freq,
                     'description': desc, 'files': files, 'rows': n,
                     'tags': len(by_tag)}
        if verbose:
            print('[sources] %-16s %8d rows / %3d tags  (%s)'
                  % (src, n, len(by_tag), ', '.join(files)), file=sys.stderr)
    return out, info


def asset_list():
    """The 10 release assets the workflow has to download."""
    return ['%s-%s.csv' % (stem, v)
            for stem, _, _, _ in SPECS.values()
            for v in ('ipv4', 'ipv6')]
