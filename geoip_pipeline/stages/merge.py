#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段：合并 + 去重（union edition）。

输入：{name: Dataset}（统一格式）
输出：geoip.dat / geoip-only-cn-private.dat / cn.txt / 可选全并集 + version 元数据

只做布尔集合语义：同名 tag 取全部源并集，重叠/相邻网段归并成最小对齐
CIDR 集。不裁决唯一归属，那是 aggregate 阶段的事。
"""
import collections
import datetime
import ipaddress
import json
import os
import sys
import time

from ..codec import write_geoip_dat
from ..interval import (assert_exact_union, overlap_count, sorted_ranges,
                        union_datasets)
from ..model import sha256
from ..sources import REGISTRY, abstain, core_names


def _sources_meta(sources, qbuild, ls_sha, info):
    from ..sources import sapics
    meta = {
        'qqwry.ipdb': {
            'repo': REGISTRY['qqwry'].repo,
            'build': qbuild,
            'build_utc': datetime.datetime.fromtimestamp(
                qbuild, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        },
        'Loyalsoldier/geoip': {
            'repo': REGISTRY['loyalsoldier'].repo,
            'file': 'https://raw.githubusercontent.com/Loyalsoldier/geoip/release/geoip.dat',
            'sha256': ls_sha,
        },
    }
    for name, i in info.items():
        if name in ('qqwry', 'loyalsoldier', 'rir', 'ip2region'):
            continue
        meta[name] = {
            'repo': sapics.REPO,
            'assets': [sapics.UPDATES + '/' + f for f in i['files']],
            'license': i['license'], 'update': i['update'],
            'description': i['description'], 'rows': i['rows'],
            'tags': i['tags'],
        }
    return meta


def run(sources, *, out, qbuild, ls_sha, info, optional=None):
    """optional: {name: Dataset} 只进显式全并集，不进核心产物。"""
    t0 = time.time()
    os.makedirs(out, exist_ok=True)
    names = [n for n in core_names() if n in sources]
    core = collections.OrderedDict((n, sources[n]) for n in names)
    print('[merge] %d core sources: %s' % (len(core), ', '.join(core)),
          file=sys.stderr)

    all_tags = sorted(set().union(*[set(d) for d in core.values()]) | {'private'})
    merged = union_datasets(core, all_tags)
    checked, nsrc = assert_exact_union(merged, core)
    print('[merge] %d tags x 2 IP versions: merged address set == union of %d sources'
          % (checked, nsrc), file=sys.stderr)

    # cn 与服务/CDN 类别的重叠报告
    cn4, cn6 = sorted_ranges(merged['cn'], 32), sorted_ranges(merged['cn'], 128)
    service = [t for t in all_tags if len(t) != 2]
    conflicts = {}
    for t in service:
        p4, a4 = overlap_count(cn4, sorted_ranges(merged[t], 32))
        p6, _ = overlap_count(cn6, sorted_ranges(merged[t], 128))
        if p4 or p6:
            conflicts[t] = {'v4_addrs': a4, 'v4_ranges': p4, 'v6_ranges': p6}

    # 核心产物：文件名与语义保持不动，已有下载链接不受重构影响
    write_geoip_dat(os.path.join(out, 'geoip.dat'), merged.items())
    lite = {t: merged[t] for t in ('cn', 'private')}
    write_geoip_dat(os.path.join(out, 'geoip-only-cn-private.dat'), lite.items())

    # 可选全并集：把隔离源也并进来
    with_ip2 = None
    opt_info = None
    if optional:
        full = collections.OrderedDict(core)
        full.update(optional)
        tags2 = sorted(set().union(*[set(d) for d in full.values()]) | {'private'})
        with_ip2 = union_datasets(full, tags2)
        assert_exact_union(with_ip2, full)
        p = os.path.join(out, 'geoip-with-ip2region.dat')
        write_geoip_dat(p, with_ip2.items())
        with open(p + '.sha256', 'w', encoding='utf-8') as f:
            f.write('%s  geoip-with-ip2region.dat\n' % sha256(p))
        opt_info = {'rows': sum(d.rows for d in optional.values()),
                    'files': sorted(set().union(*[set(d.meta.get('files', []))
                                                  for d in optional.values()]))}

    cn_txt = os.path.join(out, 'cn.txt')
    with open(cn_txt, 'w', encoding='utf-8') as f:
        for n, p, bits in merged['cn']:
            f.write('%s/%d\n' % (ipaddress.ip_address(n), p))

    n_v4 = sum(1 for cs in merged.values() for _, _, b in cs if b == 32)
    n_v6 = sum(1 for cs in merged.values() for _, _, b in cs if b == 128)
    countries = len([t for t in all_tags if len(t) == 2])
    files = ['geoip.dat', 'geoip-only-cn-private.dat', 'cn.txt']
    ver = {
        'sources': _sources_meta(core, qbuild, ls_sha, info),
        'generated_utc': datetime.datetime.now(datetime.timezone.utc)
                         .strftime('%Y-%m-%dT%H:%M:%SZ'),
        'merge': 'tag-wise union of %d IP sources, overlapping/adjacent CIDRs merged'
                 % len(core),
        'source_count': len(core),
        'source_integrity': 'asserted: merged address set == union of ALL sources, '
                            'for every tag and IP version (no address dropped, no gap swallowed)',
        'tags': all_tags,
        'countries': countries,
        'service_tags': service,
        'v4_cidrs': n_v4,
        'v6_cidrs': n_v6,
        'cn_cidrs': len(merged['cn']),
        'cn_overlap_with_service_tags': conflicts,
        'ip2region_union': ({'file': 'geoip-with-ip2region.dat',
                             'tags': len(with_ip2), 'rows': opt_info['rows'],
                             'cidrs': sum(len(v) for v in with_ip2.values()),
                             'extra_cn_cidrs': len(with_ip2['cn']) - len(merged['cn']),
                             'note': '显式可选的全 8 源并集；ip2region 的 CN 段明显宽于其它源，'
                                     '核心 geoip.dat 与极简版不含它'}
                            if with_ip2 else None),
        'files': {k: {'size': os.path.getsize(os.path.join(out, k)),
                      'sha256': sha256(os.path.join(out, k))} for k in files},
    }
    with open(os.path.join(out, 'version.json'), 'w', encoding='utf-8') as f:
        json.dump(ver, f, indent=2, ensure_ascii=False)
        f.write('\n')
    with open(os.path.join(out, 'SHA256SUMS'), 'w', encoding='utf-8') as f:
        for k in ('geoip-only-cn-private.dat', 'cn.txt'):
            f.write('%s  %s\n' % (ver['files'][k]['sha256'], k))
    with open(os.path.join(out, 'geoip.dat.sha256'), 'w', encoding='utf-8') as f:
        f.write('%s  geoip.dat\n' % ver['files']['geoip.dat']['sha256'])

    print('[merge] %d tags (%d countries + %d service), %d v4 + %d v6 CIDRs, %.1fs'
          % (len(all_tags), countries, len(service), n_v4, n_v6, time.time() - t0),
          file=sys.stderr)
    for k in files:
        print('[merge] %-30s %10d bytes' % (k, ver['files'][k]['size']),
              file=sys.stderr)
    if conflicts:
        print('[merge] cn overlaps: %s' % conflicts, file=sys.stderr)
    return ver, merged, with_ip2
