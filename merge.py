#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Merge country-level GeoIP sources into one v2ray/mosdns geoip.dat:

  A) nmgliangwei/qqwry.ipdb  (纯真 -> IPIP.net ipdb, IPv4 + IPv6)
  B) Loyalsoldier/geoip       (release 分支 geoip.dat, MaxMind GeoLite2 +
                              gaoyifan/china-operator-ip + 服务/CDN 类别)
  C) sapics/ip-location-db 的 5 个独立国家库（--sources-dir）:
     user-country / server-country / geolite2-country / dbip-country /
     iptoasn-country，统一 `start,end,cc` CSV，日更~周更~月更。

Only ISO country codes are extracted from A and C; B's country tags and its
extra service/CDN tags (cloudflare, google, telegram, ...) are kept. Everything
is normalised to lower-case tags (mosdns lower-cases country_code when loading a
dat file, and *overwrites* duplicate entries -- so one tag must appear exactly
once). Within every tag, overlapping and adjacent CIDRs are merged into the
smallest aligned CIDR set: that's the "去重" part.

RIR delegated 数据不进并集版：它是注册国基准与裁决兜底，不是地理位置声明。

Pure Python standard library.
"""
import argparse
import collections
import datetime
import hashlib
import ipaddress
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build import (IPDB, PRIVATE, merge_ranges, range_to_cidrs,
                   write_geoip_dat, sha256)
from verify import fields
from sources import load_dir as load_extra_sources, UPDATES
from ip2region import load_dir as load_ip2region


# --------------------------------------------------------------------------
# Parse a v2ray GeoIP dat into {tag: [(bits, start, end), ...]}
# --------------------------------------------------------------------------
def parse_dat(path):
    raw = open(path, 'rb').read()
    out = collections.OrderedDict()
    for num, payload in fields(raw):
        if num != 1:
            raise ValueError('bad GeoIPList field %d' % num)
        tag, nets = None, []
        for n2, v in fields(payload):
            if n2 == 1:
                tag = v.decode('ascii').strip().lower()
            elif n2 == 2:
                ip, prefix = None, None
                for n3, v3 in fields(v):
                    if n3 == 1:
                        ip = v3
                    elif n3 == 2:
                        prefix = v3
                if ip is None or prefix is None:
                    raise ValueError('incomplete CIDR')
                bits = 32 if len(ip) == 4 else 128
                if len(ip) not in (4, 16) or not (0 <= prefix <= bits):
                    raise ValueError('bad CIDR %r /%d' % (ip, prefix))
                start = int.from_bytes(ip, 'big')
                nets.append((bits, start, start + (1 << (bits - prefix)) - 1))
            else:
                raise ValueError('bad GeoIP field %d' % n2)
        if not tag:
            raise ValueError('missing country_code')
        out.setdefault(tag, []).extend(nets)
    return out


def qqwry_ranges(path):
    db = IPDB(path)
    v4, v6 = db.country_ranges()
    out = collections.defaultdict(list)
    for tag, rs in v4.items():
        out[tag].extend((32, s, e) for s, e in rs)
    for tag, rs in v6.items():
        out[tag].extend((128, s, e) for s, e in rs)
    return db.meta['build'], out


def private_ranges():
    out = []
    for s in PRIVATE:
        n = ipaddress.ip_network(s)
        bits = n.max_prefixlen
        start = int(n.network_address)
        out.append((bits, start, start + (1 << (bits - n.prefixlen)) - 1))
    return out


# --------------------------------------------------------------------------
def dedup_tag(ranges):
    """Merge overlapping/adjacent ranges, emit smallest aligned CIDR set."""
    v4 = [(s, e) for bits, s, e in ranges if bits == 32]
    v6 = [(s, e) for bits, s, e in ranges if bits == 128]
    out = []
    for bits, rs in ((32, v4), (128, v6)):
        if rs:
            for s, e in merge_ranges(rs):
                out.extend((n, p, bits) for n, p in range_to_cidrs(s, e, bits))
    return out


def overlap_count(a, b):
    """(overlapping range pairs, total addresses) of two sorted range lists."""
    i = j = pairs = n = 0
    while i < len(a) and j < len(b):
        s, e = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if s <= e:
            pairs += 1
            n += e - s + 1
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return pairs, n


def sorted_ranges(cidrs, bits):
    return merge_ranges([(n, n + (1 << (bits - p)) - 1)
                         for n, p, b in cidrs if b == bits])


def assert_exact_union(merged, sources):
    """Hard guarantee: merged == union of ALL sources, address for address.

    sources: {name: {tag: [(bits,s,e)]}}. For every tag and IP version, the
    sorted disjoint range sets must be identical -- no address dropped, and no
    gap accidentally swallowed. Checked on every build so a future refactor
    cannot silently shrink the dataset.
    """
    all_tags = set(merged) | {'private'}
    for d in sources.values():
        all_tags |= set(d)
    tags = sorted(all_tags)
    for tag in tags:
        for bits in (32, 128):
            src = []
            for d in sources.values():
                src += [(s, e) for b, s, e in d.get(tag, []) if b == bits]
            if tag == 'private':
                src += [(s, e) for b, s, e in private_ranges() if b == bits]
            u = merge_ranges(src)
            m = sorted_ranges(merged[tag], bits)
            if u != m:
                for i in range(max(len(u), len(m))):
                    a = u[i] if i < len(u) else None
                    b = m[i] if i < len(m) else None
                    if a != b:
                        raise AssertionError(
                            'address set changed: tag=%s v%d at range %d union=%s merged=%s'
                            % (tag, bits, i, a, b))
                raise AssertionError('address set changed: tag=%s v%d' % (tag, bits))
    return len(tags), len(sources)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--qqwry', default='qqwry.ipdb')
    ap.add_argument('--loyalsoldier', default='geoip.dat.input')
    ap.add_argument('--ls-sha', default='', help='sha256 of upstream geoip.dat')
    ap.add_argument('--sources-dir', default='sources',
                    help='dir with <name>-ipv4.csv / <name>-ipv6.csv')
    ap.add_argument('--ip2region-dir', default='',
                    help='optional: emits geoip-with-ip2region.dat (full 8-source union); '
                         'core geoip.dat / lite edition are NOT affected')
    ap.add_argument('--out', default='.')
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    t0 = time.time()

    qbuild, q = qqwry_ranges(args.qqwry)
    l = parse_dat(args.loyalsoldier)
    valid_cc = {t for t in l if len(t) == 2} | {t for t in q if len(t) == 2}
    extra, extra_info = load_extra_sources(args.sources_dir, valid_cc=valid_cc)
    sources = collections.OrderedDict([('qqwry', q), ('loyalsoldier', l)])
    sources.update(extra)
    print('[info] %d sources: %s' % (len(sources), ', '.join(sources)), file=sys.stderr)
    print('[info] qqwry: %d tags / %d ranges; loyalsoldier: %d tags / %d CIDRs'
          % (len(q), sum(len(x) for x in q.values()),
             len(l), sum(len(x) for x in l.values())), file=sys.stderr)

    all_tags = sorted(set().union(*[set(d) for d in sources.values()]) | {'private'})
    merged = collections.OrderedDict()
    for tag in all_tags:
        rs = []
        for d in sources.values():
            rs.extend(d.get(tag, []))
        if tag == 'private':
            rs += private_ranges()
        merged[tag] = dedup_tag(rs)

    checked, nsrc = assert_exact_union(merged, sources)
    print('[check] %d tags x 2 IP versions: merged address set == union of %d sources'
          % (checked, nsrc), file=sys.stderr)

    # conflict report: how much of `cn` is also claimed by service/CDN lists
    cn4, cn6 = sorted_ranges(merged['cn'], 32), sorted_ranges(merged['cn'], 128)
    extra = [t for t in all_tags if len(t) != 2]
    conflicts = {}
    for t in extra:
        p4, a4 = overlap_count(cn4, sorted_ranges(merged[t], 32))
        p6, _ = overlap_count(cn6, sorted_ranges(merged[t], 128))
        if p4 or p6:
            conflicts[t] = {'v4_addrs': a4, 'v4_ranges': p4, 'v6_ranges': p6}

    # ---------- outputs (names unchanged so existing download URLs stay put)
    write_geoip_dat(os.path.join(args.out, 'geoip.dat'), merged.items())
    lite = {t: merged[t] for t in ('cn', 'private')}
    write_geoip_dat(os.path.join(args.out, 'geoip-only-cn-private.dat'), lite.items())

    # ---------- optional: full union INCLUDING ip2region, as a separate file.
    # ip2region 的 CN 段比其它源宽约 6400 万 IPv4 地址，且这些地址几乎全被
    # 其它源标为 hk/tw/sg/jp/us —— 直接并进核心 cn tag 会让分流误判。
    # 因此只给一个显式可选的产物，不改动任何既有下载链接的语义。
    with_ip2 = None
    if args.ip2region_dir and os.path.isdir(args.ip2region_dir):
        ip2, ip2_info = load_ip2region(args.ip2region_dir, valid_cc=valid_cc)
        if ip2:
            full_sources = collections.OrderedDict(sources)
            full_sources['ip2region'] = ip2
            tags2 = sorted(set().union(*[set(d) for d in full_sources.values()]) | {'private'})
            with_ip2 = collections.OrderedDict()
            for tag in tags2:
                rs = []
                for d in full_sources.values():
                    rs.extend(d.get(tag, []))
                if tag == 'private':
                    rs += private_ranges()
                with_ip2[tag] = dedup_tag(rs)
            assert_exact_union(with_ip2, full_sources)
            write_geoip_dat(os.path.join(args.out, 'geoip-with-ip2region.dat'),
                            with_ip2.items())
            with open(os.path.join(args.out, 'geoip-with-ip2region.dat.sha256'),
                      'w', encoding='utf-8') as f:
                p = os.path.join(args.out, 'geoip-with-ip2region.dat')
                f.write('%s  geoip-with-ip2region.dat\n' % sha256(p))

    cn_txt = os.path.join(args.out, 'cn.txt')
    with open(cn_txt, 'w', encoding='utf-8') as f:
        for n, p, bits in merged['cn']:
            f.write('%s/%d\n' % (ipaddress.ip_address(n), p))

    n_v4 = sum(1 for cs in merged.values() for _, _, b in cs if b == 32)
    n_v6 = sum(1 for cs in merged.values() for _, _, b in cs if b == 128)
    countries = len([t for t in all_tags if len(t) == 2])
    files = ['geoip.dat', 'geoip-only-cn-private.dat', 'cn.txt']
    ver = {
        'sources': {
            'qqwry.ipdb': {
                'repo': 'https://github.com/nmgliangwei/qqwry.ipdb',
                'build': qbuild,
                'build_utc': datetime.datetime.fromtimestamp(
                    qbuild, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            },
            'Loyalsoldier/geoip': {
                'repo': 'https://github.com/Loyalsoldier/geoip',
                'file': 'https://raw.githubusercontent.com/Loyalsoldier/geoip/release/geoip.dat',
                'sha256': args.ls_sha or sha256(args.loyalsoldier),
            },
            **{
                name: {
                    'repo': 'https://github.com/sapics/ip-location-db',
                    'assets': [UPDATES + '/' + f for f in i['files']],
                    'license': i['license'], 'update': i['update'],
                    'description': i['description'], 'rows': i['rows'],
                    'tags': i['tags'],
                }
                for name, i in extra_info.items()
            },
        },
        'generated_utc': datetime.datetime.now(datetime.timezone.utc)
                         .strftime('%Y-%m-%dT%H:%M:%SZ'),
        'merge': 'tag-wise union of %d IP sources, overlapping/adjacent CIDRs merged'
                 % len(sources),
        'source_count': len(sources),
        'source_integrity': 'asserted: merged address set == union of ALL sources, '
                            'for every tag and IP version (no address dropped, no gap swallowed)',
        'tags': all_tags,
        'countries': countries,
        'service_tags': extra,
        'v4_cidrs': n_v4,
        'v6_cidrs': n_v6,
        'cn_cidrs': len(merged['cn']),
        'cn_overlap_with_service_tags': conflicts,
        'ip2region_union': ({'file': 'geoip-with-ip2region.dat',
                             'tags': len(with_ip2), 'rows': ip2_info['rows'],
                             'cidrs': sum(len(v) for v in with_ip2.values()),
                             'extra_cn_cidrs': len(with_ip2['cn']) - len(merged['cn']),
                             'note': '显式可选的全 8 源并集；ip2region 的 CN 段明显宽于其它源，'
                                     '核心 geoip.dat 与极简版不含它'}
                            if with_ip2 else None),
        'files': {k: {'size': os.path.getsize(os.path.join(args.out, k)),
                      'sha256': sha256(os.path.join(args.out, k))} for k in files},
    }
    with open(os.path.join(args.out, 'version.json'), 'w', encoding='utf-8') as f:
        json.dump(ver, f, indent=2, ensure_ascii=False)
        f.write('\n')
    with open(os.path.join(args.out, 'SHA256SUMS'), 'w', encoding='utf-8') as f:
        for k in ('geoip-only-cn-private.dat', 'cn.txt'):
            f.write('%s  %s\n' % (ver['files'][k]['sha256'], k))
    with open(os.path.join(args.out, 'geoip.dat.sha256'), 'w', encoding='utf-8') as f:
        f.write('%s  geoip.dat\n' % ver['files']['geoip.dat']['sha256'])

    print('[done] %d tags (%d countries + %d service), %d v4 + %d v6 CIDRs, %.1fs'
          % (len(all_tags), countries, len(extra), n_v4, n_v6, time.time() - t0),
          file=sys.stderr)
    for k in files:
        print('[ok] %-30s %10d bytes' % (k, ver['files'][k]['size']), file=sys.stderr)
    if ver['cn_overlap_with_service_tags']:
        print('[info] cn overlaps:', ver['cn_overlap_with_service_tags'], file=sys.stderr)


if __name__ == '__main__':
    main()
