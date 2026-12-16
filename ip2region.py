#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Parse lionsoul2014/ip2region raw IP data into country -> address ranges.

Files:
    data/ipv4_source.txt   ~36 MB / ~517k rows
    data/ipv6_source.txt   ~77 MB

Line format (7 pipe-separated fields):

    ip_range_start|ip_range_end|Country|Province|City|ISP|iso-alpha2-code

e.g.
    1.0.1.0|1.0.3.255|中国|福建省|福州市|中国电信|CN
    2001:200::|2001:200:101:ffff:ffff:ffff:ffff:ffff|Japan|Tokyo|Tokyo|WIDE Project|JP
    0.0.0.0|0.255.255.255|Reserved|Reserved|Reserved|0|0

Only the LAST field (ISO 3166-1 alpha-2) is used; province/city/ISP are
discarded. Lines whose cc is `0` (reserved / unallocated) are skipped.

Data lineage (per upstream README): ip2region community data, `[Data_Updates]`
issues, and custom data including GPS/WIFI positioning. This is an
INDEPENDENT lineage from MaxMind / RIR / cz88 / DB-IP, and is the only source
in the pool with explicit device-position signals -- useful in a weighted vote,
but also the reason it must not be blindly unioned into the `cn` tag (see
README "为什么 ip2region 单独隔离").

License: Apache-2.0 OR MIT (upstream LICENSE.md, SPDX: Apache-2.0 OR MIT).
Upstream states the raw files are updated "irregularly", but the repo is
actively maintained: data/ipv4_source.txt was last changed 2026-11-24 with
community/provider reports merged on 2026-11-21.
"""
import collections
import ipaddress
import os
import sys

FILES = {'ipv4': ('ipv4_source.txt', 32), 'ipv6': ('ipv6_source.txt', 128)}
RAW_BASE = 'https://raw.githubusercontent.com/lionsoul2014/ip2region/master/data/'


def parse_file(path, bits, valid_cc=None):
    """Yield (cc_lower, bits, start, end)."""
    skipped = 0
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        for line in f:
            if '|' not in line:
                continue
            p = line.rstrip('\r\n').split('|')
            if len(p) < 7:
                skipped += 1
                continue
            cc = p[6].strip().lower()
            if len(cc) != 2 or not cc.isalpha():
                skipped += 1                     # `0` = Reserved / unknown
                continue
            if valid_cc is not None and cc not in valid_cc:
                skipped += 1
                continue
            try:
                s = int(ipaddress.ip_address(p[0].strip()))
                e = int(ipaddress.ip_address(p[1].strip()))
            except ValueError:
                skipped += 1
                continue
            if s > e or e >= (1 << bits) or (':' in p[0]) != (bits == 128):
                skipped += 1
                continue
            yield cc, bits, s, e
    if skipped:
        print('[ip2region] %s: skipped %d reserved/non-ISO/invalid rows'
              % (os.path.basename(path), skipped), file=sys.stderr)


def load_dir(d, valid_cc=None, verbose=True):
    """Load both raw files in d. Return ({tag: [(bits,s,e)]}, info)."""
    out = collections.defaultdict(list)
    info = {'files': [], 'rows': 0}
    for version, (name, bits) in FILES.items():
        path = os.path.join(d, name)
        if not os.path.exists(path):
            if verbose:
                print('[ip2region] %s MISSING (skipped)' % name, file=sys.stderr)
            continue
        n = 0
        for cc, b, s, e in parse_file(path, bits, valid_cc=valid_cc):
            out[cc].append((bits, s, e))
            n += 1
        info['files'].append(name)
        info['rows'] += n
        if verbose:
            print('[ip2region] %-20s %8d rows' % (name, n), file=sys.stderr)
    info['tags'] = len(out)
    if not out and verbose:
        print('[ip2region] no data loaded', file=sys.stderr)
    return dict(out), info
