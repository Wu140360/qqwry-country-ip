#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Multi-source aggregation, in the sense of the "踩坑记" article:

    "多源'聚合'不等于简单'投票'。必须写死每类字段的优先次序，再留一张
     人工修正表，优先级最高。"

    - 分场景取信: 国内 (纯真/RIR 判为 CN) -> 纯真优先; 国外 -> MaxMind
      (Loyalsoldier) 优先; 两源都不覆盖时用 RIR 注册国兜底。
    - 人工修正表 corrections.txt 优先级最高。
    - 多源国家判定不一致 -> 待核对队列 review-queue.csv，不硬编答案。
    - RIR delegated 注册库当国家判定的权威基准，抽样对账出一致率报告。

Outputs (NONE of the existing files are touched):
    geoip-resolved.dat  裁决版：国家 tag 尽量互斥，服务/特殊 tag 原样保留
    accuracy.json       RIR 对账一致率（复刻文章第五节）
    review-queue.csv    多源国家判定不一致的网段
    version.json        追加 aggregation / accuracy 字段

The union version (geoip.dat) stays as-is: boolean matching in mosdns benefits
from the widest possible "是否属于某集合" answer, and its download URLs must
not change semantics.
"""
import argparse
import bisect
import collections
import csv
import datetime
import ipaddress
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build import merge_ranges, range_to_cidrs, write_geoip_dat, sha256
from merge import qqwry_ranges
from verify import fields
from rir import load_dir


# --------------------------------------------------------------------------
def parse_dat(path):
    """{tag: [(bits, start, end)]}, tag lower-cased."""
    raw = open(path, 'rb').read()
    out = collections.OrderedDict()
    for num, payload in fields(raw):
        if num != 1:
            raise ValueError('bad GeoIPList field')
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
                bits = 32 if len(ip) == 4 else 128
                s = int.from_bytes(ip, 'big')
                nets.append((bits, s, s + (1 << (bits - prefix)) - 1))
        out.setdefault(tag, []).extend(nets)
    return out


def load_corrections(path):
    """人工修正表: action,tag,cidr[,note] ; action = force | remove."""
    forces = collections.defaultdict(list)   # bits -> [(s,e,tag)]
    removes = collections.defaultdict(list)  # tag -> [(bits,s,e)]
    if not os.path.exists(path):
        return forces, removes, 0
    n = 0
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        p = [x.strip() for x in line.split(',')]
        if len(p) < 3:
            continue
        action, tag, cidr = p[0].lower(), p[1].lower(), p[2]
        try:
            net = ipaddress.ip_network(cidr, strict=False)
        except ValueError:
            print('[warn] bad correction CIDR: %s' % cidr, file=sys.stderr)
            continue
        bits = net.max_prefixlen
        s, e = int(net.network_address), int(net.broadcast_address)
        if action == 'force':
            forces[bits].append((s, e, tag))
        elif action == 'remove':
            removes[tag].append((bits, s, e))
        else:
            continue
        n += 1
    return forces, removes, n


# --------------------------------------------------------------------------
# Sweep-line 裁决
# --------------------------------------------------------------------------
def build_events(by_src, bits):
    """by_src: {src: {tag: [(bits,s,e)]}} -> sorted event list."""
    ev = []
    for src, tags in by_src.items():
        for tag, rs in tags.items():
            for b, s, e in rs:
                if b == bits:
                    ev.append((s, 1, src, tag))
                    ev.append((e + 1, -1, src, tag))
    ev.sort()
    return ev


def decide(active):
    """active: {src: set(tags)} -> (winner, scene, disagree)."""
    q = active.get('qqwry', set())
    l = active.get('loyalsoldier', set())
    r = active.get('rir', set())
    labels = {k: sorted(v)[0] for k, v in active.items() if v}
    domestic = ('cn' in q) or ('cn' in r)
    order = ('qqwry', 'loyalsoldier', 'rir') if domestic else ('loyalsoldier', 'qqwry', 'rir')
    winner = None
    for src in order:
        if labels.get(src):
            winner = labels[src]
            break
    # 两源判定不一致才算冲突；RIR 只是注册国基准，不参与"投票"
    disagree = bool(q and l and sorted(q)[0] != sorted(l)[0])
    return winner, ('cn' if domestic else 'non-cn'), disagree, labels


def resolve(q, l, rir, forces, removes, bits, review):
    """Return {tag: [(bits,s,e)]} of disjoint ranges after arbitration."""
    by_src = {'qqwry': {}, 'loyalsoldier': {}, 'rir': {}}
    for src, d in (('qqwry', q), ('loyalsoldier', l), ('rir', rir)):
        by_src[src] = {t: [(b, s, e) for b, s, e in rs if b == bits]
                       for t, rs in d.items() if len(t) == 2}
    ev = build_events(by_src, bits)
    # 修正表 force 的标签优先级最高，直接作为独立源参与
    fmap = collections.defaultdict(set)
    for s, e, tag in forces[bits]:
        fmap[(s, e)] = tag
    if fmap:
        for (s, e), tag in fmap.items():
            ev.append((s, 1, 'correction', tag))
            ev.append((e + 1, -1, 'correction', tag))
        ev.sort()

    out = collections.defaultdict(list)
    active = collections.defaultdict(set)
    cur = ev[0][0]
    i = 0
    while i < len(ev):
        pos = ev[i][0]
        if pos > cur:
            winner, scene, disagree, labels = decide(active)
            if active.get('correction'):
                winner = sorted(active['correction'])[0]
                scene = 'correction'
            if winner:
                out[winner].append((cur, pos - 1))
            if disagree:
                review.append((bits, cur, pos - 1,
                               labels.get('qqwry', ''), labels.get('loyalsoldier', ''),
                               labels.get('rir', ''), winner or '', scene,
                               'force' if scene == 'correction' else 'priority'))
        while i < len(ev) and ev[i][0] == pos:
            _, delta, src, tag = ev[i]
            if delta > 0:
                active[src].add(tag)
            else:
                active[src].discard(tag)
                if not active[src]:
                    del active[src]
            i += 1
        cur = pos
    return out


def apply_removes(d, removes):
    for tag, rs in removes.items():
        if tag not in d:
            continue
        for bits in (32, 128):
            r = [(s, e) for b, s, e in rs if b == bits]
            if not r:
                continue
            r = merge_ranges(r)
            keep = [(s, e) for b, s, e in d[tag] if b == bits]
            out = []
            for s, e in keep:
                pieces = [(s, e)]
                for a, b in r:
                    nxt = []
                    for x, y in pieces:
                        if b < x or a > y:
                            nxt.append((x, y))
                        else:
                            if x < a: nxt.append((x, a - 1))
                            if b < y: nxt.append((b + 1, y))
                    pieces = nxt
                out.extend((bits, x, y) for x, y in pieces)
            d[tag] = [x for x in d[tag] if x[0] != bits] + out
    return d


# --------------------------------------------------------------------------
# RIR 对账
# --------------------------------------------------------------------------
def flat_index(d, bits=32):
    """把 {tag: ranges} 压成排序不交叠的 (start, end, tag) 列表，便于单次二分。"""
    seg = []
    for t, rs in d.items():
        if len(t) != 2:
            continue
        for s, e in merge_ranges([(s, e) for b, s, e in rs if b == bits]):
            seg.append((s, e, t))
    seg.sort()
    out = []
    for s, e, t in seg:
        if out and s <= out[-1][1]:
            continue          # 同源国家标签重叠时保留先出现的（单源本应互斥）
        out.append((s, e, t))
    return out, [s for s, _, _ in out]


def accuracy(q, l, rir, resolved, sample=200000, seed=20261216):
    rnd = random.Random(seed)
    idx = {name: flat_index(d) for name, d in
           (('qqwry', q), ('maxmind', l), ('rir', rir), ('resolved', resolved))}
    def one(name, ip):
        arr, st = idx[name]
        j = bisect.bisect_right(st, ip) - 1
        return arr[j][2] if j >= 0 and ip <= arr[j][1] else None
    stat = collections.defaultdict(lambda: collections.Counter())
    for _ in range(sample):
        ip = rnd.randrange(1 << 32)
        b = one('rir', ip)
        for name in ('qqwry', 'maxmind', 'resolved'):
            g = one(name, ip)
            s = stat[name]
            s['sampled'] += 1
            if g is None: s['no_label'] += 1
            elif b is None: s['rir_unknown'] += 1
            else:
                s['comparable'] += 1
                if g == b: s['agree'] += 1
                else: s['disagree'] += 1
    out = {'sample_size': sample, 'seed': seed, 'ip_version': 4,
           'benchmark': 'RIR delegated registry country (allocated/assigned)',
           'note': 'RIR cc 是注册国而非物理位置；跨境 hosting/anycast 会让所有源一起错。'
                   '一致率的分母是「该源有国家标签且 RIR 也有标签」的样本。',
           'sources': {}}
    for name, s in stat.items():
        out['sources'][name] = {
            'sampled': s['sampled'], 'comparable': s['comparable'],
            'agree': s['agree'], 'disagree': s['disagree'],
            'consistency': round(s['agree'] / s['comparable'] * 100, 2) if s['comparable'] else None,
            'no_label': s['no_label'], 'rir_unknown': s['rir_unknown'],
        }
    return out


def write_review(path, rows):
    # 合并相邻且判定相同的段，控制文件体积
    merged = []
    for r in rows:
        if merged and merged[-1][0] == r[0] and merged[-1][2] + 1 == r[1] and merged[-1][3:] == r[3:]:
            merged[-1] = (r[0], merged[-1][1], r[2]) + r[3:]
        else:
            merged.append(r)
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['ip_version', 'start', 'end', 'qqwry', 'maxmind', 'rir',
                    'winner', 'scene', 'reason'])
        for bits, s, e, q, l, r, win, scene, reason in merged:
            fmt = ipaddress.IPv4Address if bits == 32 else ipaddress.IPv6Address
            w.writerow(['ipv4' if bits == 32 else 'ipv6', str(fmt(s)), str(fmt(e)),
                        q, l, r, win, scene, reason])
    return len(merged)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--qqwry', default='qqwry.ipdb')
    ap.add_argument('--loyalsoldier', default='ls-geoip.dat')
    ap.add_argument('--rir-dir', default='rir')
    ap.add_argument('--corrections', default='corrections.txt')
    ap.add_argument('--out', default='.')
    ap.add_argument('--rir-date', default='')
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    t0 = time.time()

    _, q = qqwry_ranges(args.qqwry)
    l = parse_dat(args.loyalsoldier)
    valid_cc = {t for t in l if len(t) == 2} | {t for t in q if len(t) == 2}
    rir, rir_files = load_dir(args.rir_dir, valid_cc=valid_cc)
    forces, removes, ncorr = load_corrections(args.corrections)
    print('[info] sources: qqwry=%d tags, loyalsoldier=%d tags, rir=%d countries, '
          'corrections=%d rules' % (len(q), len(l), len(rir), ncorr), file=sys.stderr)

    review = []
    resolved = collections.defaultdict(list)
    for bits in (32, 128):
        d = resolve(q, l, rir, forces, removes, bits, review)
        for t, rs in d.items():
            resolved[t].extend((bits, s, e) for s, e in rs)
    # 服务/特殊类别原样保留（不参与国家裁决）
    services = sorted(t for t in l if len(t) != 2)
    for t in services:
        resolved[t] = list(l[t])
    apply_removes(resolved, removes)

    # 每个 tag 归并成最小 CIDR 集
    entries = collections.OrderedDict()
    for t in sorted(resolved):
        entries[t] = []
        for bits in (32, 128):
            rs = [(s, e) for b, s, e in resolved[t] if b == bits]
            for s, e in merge_ranges(rs):
                entries[t].extend((n, p, bits) for n, p in range_to_cidrs(s, e, bits))

    write_geoip_dat(os.path.join(args.out, 'geoip-resolved.dat'), entries.items())
    nq = write_review(os.path.join(args.out, 'review-queue.csv'), review)
    acc = accuracy(q, l, rir, resolved)

    with open(os.path.join(args.out, 'accuracy.json'), 'w', encoding='utf-8') as f:
        json.dump(acc, f, indent=2, ensure_ascii=False)
        f.write('\n')

    # RIR 指纹：每日洗库链用它判断权威基准是否变化（即使两个 IP 库都没动）
    import hashlib
    h = hashlib.sha256()
    for name in rir_files:
        with open(os.path.join(args.rir_dir, name), 'rb') as rf:
            h.update(rf.read())
    rir_fp = h.hexdigest()

    ver_path = os.path.join(args.out, 'version.json')
    ver = json.load(open(ver_path, encoding='utf-8')) if os.path.exists(ver_path) else {}
    ver['aggregation'] = {
        'method': '场景优先级 + RIR 权威兜底 + 人工修正表（非投票）',
        'priority_domestic': ['qqwry(纯真)', 'maxmind(Loyalsoldier)', 'rir'],
        'priority_overseas': ['maxmind(Loyalsoldier)', 'qqwry(纯真)', 'rir'],
        'domestic_rule': '纯真或 RIR 判为 CN 的段按国内优先级，其余按国外优先级',
        'corrections': 'corrections.txt，force > 一切；remove 从指定 tag 剔除',
        'rir_benchmark': '五家 RIR delegated（allocated/assigned），注册国口径',
        'rir_files': rir_files,
        'rir_snapshot': args.rir_date or 'see generated_utc',
        'rir_fingerprint': rir_fp,
        'review_queue': 'review-queue.csv：多源国家判定不一致的网段，人工采纳或忽略',
        'resolved_dat': 'geoip-resolved.dat：国家 tag 互斥裁决版；服务 tag 原样保留',
        'union_dat': 'geoip.dat 仍是两源并集，语义与下载链接不变',
        'service_tags': services,
        'resolved_tags': len(entries),
        'resolved_v4_cidrs': sum(1 for cs in entries.values() for _, _, b in cs if b == 32),
        'resolved_v6_cidrs': sum(1 for cs in entries.values() for _, _, b in cs if b == 128),
        'review_rows': nq,
        'correction_rules': ncorr,
    }
    ver['accuracy'] = acc
    with open(ver_path, 'w', encoding='utf-8') as f:
        json.dump(ver, f, indent=2, ensure_ascii=False)
        f.write('\n')
    with open(os.path.join(args.out, 'geoip-resolved.dat.sha256'), 'w', encoding='utf-8') as f:
        f.write('%s  geoip-resolved.dat\n' % sha256(os.path.join(args.out, 'geoip-resolved.dat')))

    print('[done] resolved: %d tags, %d v4 + %d v6 CIDRs, review rows %d, %.1fs'
          % (len(entries), ver['aggregation']['resolved_v4_cidrs'],
             ver['aggregation']['resolved_v6_cidrs'], nq, time.time() - t0),
          file=sys.stderr)
    print('[accuracy] ' + ', '.join('%s %.2f%%' % (k, v['consistency'])
          for k, v in acc['sources'].items() if v['consistency'] is not None),
          file=sys.stderr)


if __name__ == '__main__':
    main()
