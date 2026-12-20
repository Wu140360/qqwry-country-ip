#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""qqwry-country-ip 统一流水线入口。

    python3 pipeline.py sources                      # 列出注册的数据源
    python3 pipeline.py fetch-basics --cache cache   # 每日必拉：RIR + sapics CSV
    python3 pipeline.py check --cache cache          # 轻量探针 + 指纹 → 是否重建
    python3 pipeline.py fetch-full --cache cache     # 变化时才拉：ipdb / dat / ip2region
    python3 pipeline.py build --cache cache --out .  # 解析 → 并集去重 → 投票裁决
    python3 pipeline.py verify --out .               # 产物自检
    python3 pipeline.py agreement --cache cache --out .      # 两两冲突量 + 相对裁决版正确率
    python3 pipeline.py release-notes --cache cache --out .  # Release 说明
    python3 pipeline.py normalize --cache cache --out cache/normalized

所有源模块在 geoip_pipeline/sources/，合并去重与裁决在 geoip_pipeline/stages/。
"""
import argparse
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from geoip_pipeline import sources as S
from geoip_pipeline.model import fingerprint
from geoip_pipeline.sources import base
from geoip_pipeline.stages import (agreement as agreement_stage, aggregate,
                                   merge, release_notes, verify as verify_stage)

UPSTREAM_TIMES = 'upstream_times.json'

PRODUCTS = [
    'geoip.dat', 'geoip-only-cn-private.dat', 'geoip-with-ip2region.dat',
    'geoip-resolved.dat', 'geoip-resolved-priority.dat',
]


def _out(s):
    print(s, file=sys.stderr, flush=True)


def _cache_files(root, prov, suffix):
    d = os.path.join(root, prov)
    if not os.path.isdir(d):
        return []
    return [os.path.join(d, f) for f in sorted(os.listdir(d)) if f.endswith(suffix)]


def compute_fingerprints(root, probes=None):
    """与 version.json 记录口径一致的指纹集合。"""
    probes = probes or {}
    rir = sorted(os.path.join(root, 'rir', f)
                 for f in os.listdir(os.path.join(root, 'rir'))
                 if f.startswith('delegated-')) if os.path.isdir(os.path.join(root, 'rir')) else []
    sapics = _cache_files(root, 'sapics', '.csv')
    ip2 = _cache_files(root, 'ip2region', '.txt')
    return {
        'rir': fingerprint(rir),
        'sapics': fingerprint(sapics),
        'ip2region': fingerprint(ip2),
        'extra': fingerprint(sapics + ip2),
        'ip2region_cache_key': probes.get('ip2region', {}).get('cache_key', ''),
    }


def load_probes(root):
    p = os.path.join(root, 'probes.json')
    return json.load(open(p, encoding='utf-8')) if os.path.exists(p) else {}


def save_probes(root, probes):
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, 'probes.json'), 'w', encoding='utf-8') as f:
        json.dump(probes, f, indent=2, ensure_ascii=False)
        f.write('\n')


def collect_probes(root, token=None):
    probes = {}
    for name in ('qqwry', 'loyalsoldier', 'ip2region'):
        spec = S.REGISTRY[name]
        try:
            probes[spec.provider] = S.probe(spec, root, token=token) \
                if name == 'ip2region' else S.probe(spec, root)
        except Exception as e:                      # noqa: BLE001
            _out('[warn] probe failed for %s: %s' % (name, e))
            probes[spec.provider] = {}
    return probes


# --------------------------------------------------------------------------
def cmd_sources(args):
    for name, spec in S.REGISTRY.items():
        print('%-18s provider=%-12s family=%-14s role=%-9s core=%-5s abstain=%-5s %s'
              % (name, spec.provider, spec.family, spec.role,
                 spec.in_core_union, spec.abstain, spec.license))


def cmd_fetch_basics(args):
    files = S.fetch_all(args.cache, only={'rir', 'sapics'})
    _out('[fetch-basics] %d files in %s' % (len(files), args.cache))


def cmd_check(args):
    token = os.environ.get('GH_TOKEN')
    probes = collect_probes(args.cache, token=token)
    save_probes(args.cache, probes)
    # 各源上游最近更新时间：只做轻量 API / 本地解析，失败记 n/a 不阻断
    times = S.last_updated_all(args.cache, probes=probes, token=token)
    os.makedirs(args.cache, exist_ok=True)
    with open(os.path.join(args.cache, UPSTREAM_TIMES), 'w', encoding='utf-8') as f:
        json.dump(times, f, indent=2, ensure_ascii=False)
        f.write('\n')
    _out('[check] upstream timestamps: %d/%d resolved'
          % (len(times), len(S.REGISTRY)))
    fp = compute_fingerprints(args.cache, probes)
    qbuild = probes.get('qqwry', {}).get('build', 0)
    lssha = probes.get('loyalsoldier', {}).get('sha256', '')
    ip2key = fp['ip2region_cache_key']

    v = json.load(open(args.version, encoding='utf-8')) if os.path.exists(args.version) else {}
    a = v.get('aggregation', {})
    old_q = v.get('sources', {}).get('qqwry.ipdb', {}).get('build', 0)
    old_ls = v.get('sources', {}).get('Loyalsoldier/geoip', {}).get('sha256', '')
    old_rir = a.get('rir_fingerprint', '')
    old_extra = a.get('extra_sources_fingerprint', '')
    old_ip2key = a.get('ip2region_cache_key', '')
    # check 发生在 ip2region 缓存恢复之前，用 blob sha 代替本地文件指纹比较；
    # sapics CSV 已在此步之前下载完毕，可直接算本地指纹。
    sapics_changed = fp['sapics'] != a.get('sapics_fingerprint', '')
    force = args.force or os.environ.get('FORCE', 'false') == 'true'
    changed = bool(qbuild != old_q or lssha != old_ls or fp['rir'] != old_rir or
                   sapics_changed or ip2key != old_ip2key or
                   force or args.event == 'push')
    vals = {'changed': str(changed).lower(), 'qbuild': qbuild, 'lssha': lssha,
            'ip2key': ip2key, 'sapics_fingerprint': fp['sapics']}
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as f:
            for k, x in vals.items():
                f.write('%s=%s\n' % (k, x))
    _out('[check] qqwry %s (was %s), ls %s (was %s)' %
         (qbuild, old_q, lssha[:12], old_ls[:12] or 'n/a'))
    _out('[check] rir %s (was %s), sapics %s, ip2key %s, changed=%s'
         % (fp['rir'][:12], old_rir[:12] or 'n/a', fp['sapics'][:12],
            ip2key[:12] or 'n/a', changed))
    return 0


def _sapics_only(old_extra, a):
    """兼容旧版 version.json：仅有 extra 指纹时退化为直接比较。"""
    return a.get('sapics_fingerprint', old_extra)


def cmd_fetch_full(args):
    probes = load_probes(args.cache)
    only = {'qqwry', 'loyalsoldier'}
    # ip2region 由 actions/cache 按 blob sha 缓存；目录里缺文件才下载
    d = os.path.join(args.cache, 'ip2region')
    key_file = os.path.join(d, '.cache_key')
    key = probes.get('ip2region', {}).get('cache_key', '')
    have = all(os.path.exists(os.path.join(d, f))
               for f in ('ipv4_source.txt', 'ipv6_source.txt'))
    cached_key = open(key_file).read().strip() if os.path.exists(key_file) else ''
    cache_hit = have and (not key or cached_key == key)
    if cache_hit:
        _out('[fetch-full] ip2region cache hit, skipping 113 MB download')
    else:
        only.add('ip2region')
    files = S.fetch_all(args.cache, probes=probes, only=only)
    if 'ip2region' in only:
        open(key_file, 'w', encoding='utf-8').write(key)
    _out('[fetch-full] %d files' % len(files))


def cmd_build(args):
    root = args.cache
    sources, benchmark, info = S.load_all(root, verbose=args.verbose)
    if benchmark is None:
        raise RuntimeError('RIR benchmark missing')
    probes = load_probes(root)
    fp = compute_fingerprints(root, probes)

    qbuild = probes.get('qqwry', {}).get('build') or \
        sources['qqwry'].meta.get('build', 0)
    lssha = probes.get('loyalsoldier', {}).get('sha256', '')
    optional = {k: v for k, v in sources.items()
                if not S.REGISTRY[k].in_core_union}

    ver, merged, with_ip2 = merge.run(
        sources, out=args.out, qbuild=qbuild, ls_sha=lssha, info=info,
        optional=optional)
    aggregate.run(
        sources, benchmark, out=args.out, info=info, fingerprints=fp,
        weight_mode=args.weight_mode, corrections=args.corrections,
        rir_date=args.rir_date or datetime.datetime.now(
            datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))
    # check 阶段在缓存恢复前无法看到 ip2region 文件，用 blob sha 作变更探针
    p = os.path.join(args.out, 'version.json')
    v = json.load(open(p, encoding='utf-8'))
    v['aggregation']['ip2region_cache_key'] = fp['ip2region_cache_key']
    v['aggregation']['sapics_fingerprint'] = fp['sapics']
    # 结构化源元数据，供 Release 对比矩阵与审计使用
    v['source_matrix'] = info
    with open(p, 'w', encoding='utf-8') as f:
        json.dump(v, f, indent=2, ensure_ascii=False)
        f.write('\n')
    _out('[build] done, %d sources / %d tags' % (len(sources), len(merged)))


def cmd_verify(args):
    ver = os.path.join(args.out, 'version.json')
    for name in PRODUCTS:
        p = os.path.join(args.out, name)
        if not os.path.exists(p):
            _out('[verify] %s MISSING (skipped)' % name)
            continue
        verify_stage.verify(p, ver)
        import subprocess
        checksum = os.path.join(args.out, name + '.sha256')
        if os.path.exists(checksum):
            subprocess.run(['sha256sum', '-c', name + '.sha256'],
                           cwd=args.out, check=True)
    import subprocess
    subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=args.out, check=True)
    _out('[verify] all products OK')


def cmd_agreement(args):
    data, jp, mp = agreement_stage.run(
        out=args.out, cache=args.cache,
        resolved_path=os.path.join(args.out, 'geoip-resolved.dat'),
        version=os.path.join(args.out, 'version.json'),
        times_path=os.path.join(args.cache, UPSTREAM_TIMES))
    _out('[agreement] %s / %s' % (jp, mp))
    print(open(mp, encoding='utf-8').read())


def cmd_release_notes(args):
    notes, matrix = release_notes.run(
        out=args.out,
        version=os.path.join(args.out, 'version.json'),
        accuracy=os.path.join(args.out, 'accuracy.json'),
        times_path=os.path.join(args.cache, UPSTREAM_TIMES))
    _out('[release-notes] %s / %s' % (notes, matrix))
    # 打印矩阵，方便 Actions 日志里直接看到
    print(open(matrix, encoding='utf-8').read())


def cmd_normalize(args):
    os.makedirs(args.out, exist_ok=True)
    root = args.cache
    sources, benchmark, info = S.load_all(root, verbose=False)
    all_ds = dict(sources)
    if benchmark:
        all_ds['rir'] = benchmark
    for name, ds in all_ds.items():
        p = os.path.join(args.out, name + '.tsv.gz')
        base.write_normalized(ds, p)
        _out('[normalize] %-18s %8d rows -> %s' % (name, ds.rows, p))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('sources')
    p.set_defaults(func=cmd_sources)
    p = sub.add_parser('fetch-basics')
    p.add_argument('--cache', default='cache')
    p.set_defaults(func=cmd_fetch_basics)
    p = sub.add_parser('check')
    p.add_argument('--cache', default='cache')
    p.add_argument('--version', default='version.json')
    p.add_argument('--force', action='store_true')
    p.add_argument('--event', default='')
    p.set_defaults(func=cmd_check)
    p = sub.add_parser('fetch-full')
    p.add_argument('--cache', default='cache')
    p.set_defaults(func=cmd_fetch_full)
    p = sub.add_parser('build')
    p.add_argument('--cache', default='cache')
    p.add_argument('--out', default='.')
    p.add_argument('--rir-date', default='')
    p.add_argument('--weight-mode', choices=['family', 'rir'], default='family')
    p.add_argument('--corrections', default='corrections.txt')
    p.add_argument('--verbose', action='store_true', default=True)
    p.set_defaults(func=cmd_build)
    p = sub.add_parser('verify')
    p.add_argument('--out', default='.')
    p.set_defaults(func=cmd_verify)
    p = sub.add_parser('agreement')
    p.add_argument('--cache', default='cache')
    p.add_argument('--out', default='.')
    p.set_defaults(func=cmd_agreement)
    p = sub.add_parser('release-notes')
    p.add_argument('--cache', default='cache')
    p.add_argument('--out', default='.')
    p.set_defaults(func=cmd_release_notes)
    p = sub.add_parser('normalize')
    p.add_argument('--cache', default='cache')
    p.add_argument('--out', default='cache/normalized')
    p.set_defaults(func=cmd_normalize)
    args = ap.parse_args()
    return args.func(args) or 0


if __name__ == '__main__':
    sys.exit(main())
