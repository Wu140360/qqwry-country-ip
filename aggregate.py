#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Multi-source aggregation, in the sense of the "踩坑记" article, but with a
weighted vote instead of a lexicographic priority:

    "多源'聚合'不等于简单'投票'。必须写死每类字段的优先次序，再留一张
     人工修正表，优先级最高。"

The article's warning applies to FIELD-LEVEL division of labour (国内省市 /
运营商 / 国外 ASN, where sources are not interchangeable). Here every source
provides exactly one field: an ISO country code. That is precisely the case
where a weighted vote beats a lexicographic priority -- a priority order is
just a degenerate weight vector (1, 0, 0, ...), which has zero tolerance for a
single source's occasional mistake, and its order was derived from a fragile
~6pp spread of RIR consistency.

Key design decisions:

    * Weights come from DATA LINEAGE, not from the RIR benchmark. Sources of
      the same family (two MaxMind derivatives, two sapics compilations) split
      one family vote, so correlated sources cannot double-count.
    * `iptoasn` (ASN registration country, same origin as RIR) and the RIR
      benchmark itself ABSTAIN from voting. Using them as votes would be
      circular reasoning and would drag the answer towards registry country
      rather than physical / user location. RIR is demoted to: audit metric +
      last-resort fallback.
    * RIR consistency is still computed and published (accuracy.json), but
      ONLY as an audit metric. It no longer generates the priority order.
      `--weight-mode rir` is kept for users who explicitly want that anchor.
    * A weak, explicit, tunable scene prior remains: on domestic ranges the
      cz88 (纯真) family gets DOMESTIC_BOOST instead of being force-ranked
      first. It is a declared prior, not data-derived, and is recorded in
      version.json.
    * corrections.txt still overrides everything (force > vote).
    * Disagreements go to review-queue.csv with a winning MARGIN, so a human
      can sort by how unsure the vote actually was.

Outputs (NONE of the existing files are touched):
    geoip-resolved.dat  投票裁决版：国家 tag 互斥，服务/特殊 tag 原样保留
    accuracy.json       RIR 对账（审计用）+ 两种裁决法差异
    review-queue.csv    源间判定不一致的网段（含边际）
    version.json        追加 aggregation 字段

The union version (geoip.dat) stays as-is: boolean matching in mosdns benefits
from the widest possible "是否属于某集合" answer, and its download URLs must
not change semantics.
"""
import argparse
import bisect
import collections
import csv
import hashlib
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
from sources import load_dir as load_extra_sources, BENCHMARK_ALIGNED
from ip2region import load_dir as load_ip2region

# ---------------------------------------------------------------------------
# 数据血缘分组：同家族共享一票，避免同源源重复计票
# ---------------------------------------------------------------------------
FAMILIES = collections.OrderedDict([
    ('maxmind',   ['loyalsoldier', 'geolite2']),       # MaxMind GeoLite2 血缘
    ('sapics',    ['user_country', 'server_country']), # sapics RIR/BGP/geofeed 汇编
    ('cz88',      ['qqwry']),                         # 纯真 / CZ88
    ('dbip',      ['dbip']),                          # DB-IP 商业库精简版
    ('ip2region', ['ip2region']),                     # 社区 + Issues + GPS/WIFI 定位
])
DOMESTIC_BOOST = 1.5   # 国内场景对 cz88 家族的显式先验加成（可调，非数据推导）
MARGIN_REVIEW = 0.26   # 低于此边际（平票或接近平票）的段优先人工核对
ABSTAIN = set(BENCHMARK_ALIGNED) | {'rir'}


def family_weights(sources):
    """每个家族总权重 1，组内均分；未分组的源不投票。"""
    w = {}
    for fam, members in FAMILIES.items():
        present = [m for m in members if m in sources]
        if not present:
            continue
        each = 1.0 / len(present)
        for m in present:
            w[m] = each
    return w


def rir_weights(acc, sources):
    """可选：用 RIR 一致率归一化做权重（会重新把答案锚向注册国）。"""
    vals = {s: acc['sources'][s]['consistency'] or 0 for s in sources}
    total = sum(vals.values()) or 1.0
    n = len(FAMILIES)
    return {s: v / total * n for s, v in vals.items()}


def build_weights(mode, acc, sources):
    if mode == 'rir':
        return rir_weights(acc, sources), 'rir-consistency (normalised, benchmark-anchored)'
    return family_weights(sources), 'lineage-family equal weight (benchmark-independent)'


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
    forces = collections.defaultdict(list)
    removes = collections.defaultdict(list)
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
    """同一 (源, tag) 内先归并相邻/重叠区间再生成事件。

    归并是等价变换（扫描线看到的活跃集合完全不变），但能把事件数从
    ~890 万降到 ~340 万（IPv4），是让 8 源构建跑得进内存的关键。
    """
    ev = []
    for src, tags in by_src.items():
        for tag, rs in tags.items():
            for s, e in merge_ranges([(s, e) for b, s, e in rs if b == bits]):
                ev.append((s, 1, src, tag))
                ev.append((e + 1, -1, src, tag))
    ev.sort()
    return ev


def decide_vote(active, weights):
    """加权投票：返回 (winner, fallback, scene, disagree, labels, claims, margin).

    claims = [(tag, src, weight)] 便于写进待核对队列。
    """
    labels = {k: sorted(v)[0] for k, v in active.items() if v}
    domestic = ('cn' in active.get('qqwry', set())) or ('cn' in active.get('rir', set()))
    scores = collections.defaultdict(float)
    claims = []
    for src, w in weights.items():
        t = labels.get(src)
        if not t:
            continue
        ww = w * (DOMESTIC_BOOST if domestic and src in FAMILIES['cz88'] else 1.0)
        scores[t] += ww
        claims.append((t, src, ww))
    # 平票按 tag 字典序，保证构建完全可复现
    order = sorted(scores, key=lambda t: (-scores[t], t))
    total = sum(scores.values())
    winner = order[0] if total else None
    second = scores[order[1]] if len(order) > 1 else 0.0
    margin = (scores[winner] - second) / total if total else 1.0
    fallback = labels.get('rir') if total == 0 else None
    disagree = len(order) > 1
    return winner, fallback, ('cn' if domestic else 'non-cn'), disagree, labels, claims, margin


def decide_priority(active, domestic_order, overseas_order, ip_sources):
    """旧的字典序优先级，保留作对比（等价于退化的 1,0,0,... 权重）。"""
    labels = {k: sorted(v)[0] for k, v in active.items() if v}
    domestic = ('cn' in active.get('qqwry', set())) or ('cn' in active.get('rir', set()))
    order = domestic_order if domestic else overseas_order
    winner = None
    for src in order:
        if labels.get(src):
            winner = labels[src]
            break
    claims = {labels[s]: s for s in ip_sources if labels.get(s)}
    conflicting = sorted(claims.items())
    disagree = len(conflicting) > 1
    return winner, ('cn' if domestic else 'non-cn'), disagree, labels, conflicting


def make_events(sources, rir, bits):
    by_src = {name: {t: [(b, s, e) for b, s, e in rs if b == bits]
                     for t, rs in d.items() if len(t) == 2}
              for name, d in sources.items()}
    by_src['rir'] = {t: [(b, s, e) for b, s, e in rs if b == bits]
                     for t, rs in rir.items() if len(t) == 2}
    return build_events(by_src, bits)


def resolve(sources, rir, forces, bits, review, weights, mode,
            domestic_order=None, overseas_order=None, ev=None):
    """Return {tag: [(s,e)]} of disjoint ranges after arbitration (one IP version).

    ev: 预构造的事件列表；两种裁决法复用同一份，避免重复构造占内存。
    """
    ip_sources = list(sources)
    if ev is None:
        ev = make_events(sources, rir, bits)
    # 修正表 force 的标签优先级最高，直接作为独立源参与
    fmap = {}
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
            if mode == 'vote':
                winner, fallback, scene, disagree, labels, claims, margin = decide_vote(
                    active, weights)
                srcs = '|'.join(s for _, s, _ in claims)
                labs = '|'.join('%s:%s:%.2f' % (s, t, w) for t, s, w in claims)
            else:
                winner, scene, disagree, labels, conflicting = decide_priority(
                    active, domestic_order, overseas_order, ip_sources)
                fallback, margin = labels.get('rir') if winner is None else None, 1.0
                srcs = '|'.join(s for _, s in conflicting)
                labs = '|'.join('%s:%s' % (s, t) for t, s in conflicting)
            reason = 'priority'
            if active.get('correction'):
                winner = sorted(active['correction'])[0]
                fallback = None
                scene = 'correction'
                reason = 'force'
            chosen = winner or fallback
            if chosen:
                out[chosen].append((cur, pos - 1))
            if disagree:
                review.append((bits, cur, pos - 1, srcs, labs,
                               chosen or '', scene, reason, '%.3f' % margin))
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
# RIR 对账（审计用，不再生成权重）
# --------------------------------------------------------------------------
def flat_index(d, bits=32):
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
            continue
        out.append((s, e, t))
    return out, [s for s, _, _ in out]


def _sample_ips(sample, seed):
    rnd = random.Random(seed)
    return [rnd.randrange(1 << 32) for _ in range(sample)]


def accuracy(datasets, benchmark, ips, seed=20261216):
    idx = {name: flat_index(d) for name, d in datasets.items()}
    idx['__benchmark__'] = flat_index(benchmark)
    def one(name, ip):
        arr, st = idx[name]
        j = bisect.bisect_right(st, ip) - 1
        return arr[j][2] if j >= 0 and ip <= arr[j][1] else None
    names = [n for n in datasets if n != '__benchmark__']
    stat = {n: collections.Counter() for n in names}
    for ip in ips:
        b = one('__benchmark__', ip)
        for name in names:
            g = one(name, ip)
            s = stat[name]
            s['sampled'] += 1
            if g is None: s['no_label'] += 1
            elif b is None: s['rir_unknown'] += 1
            else:
                s['comparable'] += 1
                if g == b: s['agree'] += 1
                else: s['disagree'] += 1
    out = {'sample_size': len(ips), 'seed': seed, 'ip_version': 4,
           'benchmark': 'RIR delegated registry country (allocated/assigned)',
           'role': 'AUDIT ONLY -- this metric no longer generates any weight or priority',
           'note': 'RIR cc 是注册国而非物理位置；跨境 hosting/anycast 会让所有源一起错。'
                   '一致率的分母是「该源有国家标签且 RIR 也有标签」的样本。'
                   '不得据此把整体判定锚向注册国。',
           'sources': {}}
    for name, s in stat.items():
        out['sources'][name] = {
            'sampled': s['sampled'], 'comparable': s['comparable'],
            'agree': s['agree'], 'disagree': s['disagree'],
            'consistency': round(s['agree'] / s['comparable'] * 100, 2) if s['comparable'] else None,
            'no_label': s['no_label'], 'rir_unknown': s['rir_unknown'],
        }
    return out


def method_comparison(a, b, ips):
    """量化两种裁决法到底改了多少判定（不依赖 RIR）。"""
    ia, sa = flat_index(a)
    ib, sb = flat_index(b)
    def one(arr, st, ip):
        j = bisect.bisect_right(st, ip) - 1
        return arr[j][2] if j >= 0 and ip <= arr[j][1] else None
    both = diff = only_a = only_b = 0
    for ip in ips:
        x, y = one(ia, sa, ip), one(ib, sb, ip)
        if x and y:
            both += 1
            if x != y: diff += 1
        elif x: only_a += 1
        elif y: only_b += 1
    return {'sample_size': len(ips), 'both_labelled': both,
            'different_country': diff,
            'different_pct_of_both': round(diff / both * 100, 2) if both else None,
            'only_vote': only_a, 'only_priority': only_b,
            'note': '不含 RIR，纯粹比较两种裁决法的输出差异'}


def rank_sources(acc, sources):
    """仅用于审计展示；基准同源源单独标注，不再影响任何权重。"""
    def key(name):
        c = acc['sources'][name]['consistency']
        return (-(c if c is not None else -1), name)
    return sorted(sources, key=key)


def write_review(path, rows):
    merged = []
    for r in rows:
        if merged and merged[-1][0] == r[0] and merged[-1][2] + 1 == r[1] and merged[-1][3:] == r[3:]:
            merged[-1] = (r[0], merged[-1][1], r[2]) + r[3:]
        else:
            merged.append(r)
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['ip_version', 'start', 'end', 'voting_sources', 'weighted_labels',
                    'winner', 'scene', 'reason', 'margin'])
        for bits, s, e, srcs, labs, win, scene, reason, margin in merged:
            fmt = ipaddress.IPv4Address if bits == 32 else ipaddress.IPv6Address
            w.writerow(['ipv4' if bits == 32 else 'ipv6', str(fmt(s)), str(fmt(e)),
                        srcs, labs, win, scene, reason, margin])
    return len(merged), sum(1 for r in merged if float(r[8]) < MARGIN_REVIEW)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--qqwry', default='qqwry.ipdb')
    ap.add_argument('--loyalsoldier', default='ls-geoip.dat')
    ap.add_argument('--sources-dir', default='sources')
    ap.add_argument('--rir-dir', default='rir')
    ap.add_argument('--corrections', default='corrections.txt')
    ap.add_argument('--out', default='.')
    ap.add_argument('--rir-date', default='')
    ap.add_argument('--ip2region-dir', default='',
                    help='dir with ipv4_source.txt / ipv6_source.txt; empty = skip')
    ap.add_argument('--weight-mode', choices=['family', 'rir'], default='family',
                    help='family = lineage-equal (recommended); rir = consistency-anchored')
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    t0 = time.time()

    _, q = qqwry_ranges(args.qqwry)
    l = parse_dat(args.loyalsoldier)
    valid_cc = {t for t in l if len(t) == 2} | {t for t in q if len(t) == 2}
    extra, extra_info = load_extra_sources(args.sources_dir, valid_cc=valid_cc)
    rir, rir_files = load_dir(args.rir_dir, valid_cc=valid_cc)
    forces, removes, ncorr = load_corrections(args.corrections)
    sources = collections.OrderedDict([('qqwry', q), ('loyalsoldier', l)])
    sources.update(extra)
    ip2_info = None
    if args.ip2region_dir and os.path.isdir(args.ip2region_dir):
        ip2, ip2_info = load_ip2region(args.ip2region_dir, valid_cc=valid_cc)
        if ip2:
            sources['ip2region'] = ip2
    print('[info] %d IP sources: %s; RIR %d countries; %d correction rules'
          % (len(sources), ', '.join(sources), len(rir), ncorr), file=sys.stderr)

    ips = _sample_ips(200000, 20261216)
    acc0 = accuracy(sources, rir, ips)
    weights, weight_desc = build_weights(args.weight_mode, acc0, sources)
    print('[weights] %s: %s' % (args.weight_mode,
          ', '.join('%s=%.2f' % (k, v) for k, v in weights.items())), file=sys.stderr)
    print('[audit] RIR consistency (NOT used for weights): ' +
          ', '.join('%s %.2f%%' % (k, acc0['sources'][k]['consistency'])
                    for k in rank_sources(acc0, sources)), file=sys.stderr)

    # 旧的字典序顺序，仅作为对比基线（一致率排序在此只影响对比组）
    rank = rank_sources(acc0, sources)
    normal = [s for s in rank if s not in BENCHMARK_ALIGNED]
    aligned = [s for s in rank if s in BENCHMARK_ALIGNED]
    audit_rank = normal + aligned
    domestic_order = ['qqwry'] + [s for s in audit_rank if s != 'qqwry'] + ['rir']
    overseas_order = audit_rank + ['rir']

    review = []
    voted = collections.defaultdict(list)
    priority_all = collections.defaultdict(list)
    import gc
    for bits in (32, 128):
        ev = make_events(sources, rir, bits)
        d = resolve(sources, rir, forces, bits, review, weights, 'vote', ev=ev)
        for t, rs in d.items():
            voted[t].extend((bits, s, e) for s, e in rs)
        del d
        # 对比组：字典序优先级（等价于退化权重 1,0,0,...），复用同一事件列表
        d2 = resolve(sources, rir, forces, bits, [], weights, 'priority',
                     domestic_order, overseas_order, ev=ev)
        for t, rs in d2.items():
            priority_all[t].extend((bits, s, e) for s, e in rs)
        del d2, ev
        gc.collect()
    # flat_index 默认只取 IPv4，无需再单独保留一份 priority_v4
    cmp = method_comparison(voted, priority_all, ips)

    # 服务/特殊类别原样保留（不参与国家裁决）
    services = sorted(t for t in l if len(t) != 2)
    for t in services:
        voted[t] = list(l[t])
        priority_all[t] = list(l[t])
    apply_removes(voted, removes)
    apply_removes(priority_all, removes)

    def to_entries(d):
        out = collections.OrderedDict()
        for t in sorted(d):
            out[t] = []
            for bits in (32, 128):
                rs = [(s, e) for b, s, e in d[t] if b == bits]
                for s, e in merge_ranges(rs):
                    out[t].extend((n, p, bits) for n, p in range_to_cidrs(s, e, bits))
        return out

    entries = to_entries(voted)
    priority_entries = to_entries(priority_all)
    write_geoip_dat(os.path.join(args.out, 'geoip-resolved.dat'), entries.items())
    write_geoip_dat(os.path.join(args.out, 'geoip-resolved-priority.dat'),
                    priority_entries.items())
    nq, nlow = write_review(os.path.join(args.out, 'review-queue.csv'), review)
    full = dict(sources)
    full['resolved'] = voted
    full['priority'] = priority_all
    acc = accuracy(full, rir, ips)
    acc['method_comparison'] = cmp
    with open(os.path.join(args.out, 'accuracy.json'), 'w', encoding='utf-8') as f:
        json.dump(acc, f, indent=2, ensure_ascii=False)
        f.write('\n')

    h = hashlib.sha256()
    for name in rir_files:
        with open(os.path.join(args.rir_dir, name), 'rb') as rf:
            h.update(rf.read())
    rir_fp = h.hexdigest()
    # 与 CI 的 check 步骤保持完全相同的口径：
    # sources/*.csv + ip2region/*.txt，按相对路径排序后逐文件 update。
    pairs = [(os.path.join(args.sources_dir, x), 'sources/' + x)
             for x in os.listdir(args.sources_dir) if x.endswith('.csv')]
    if args.ip2region_dir and os.path.isdir(args.ip2region_dir):
        pairs += [(os.path.join(args.ip2region_dir, x), 'ip2region/' + x)
                  for x in os.listdir(args.ip2region_dir) if x.endswith('.txt')]
    h2 = hashlib.sha256()
    for path, _ in sorted(pairs, key=lambda t: t[1]):
        with open(path, 'rb') as rf:
            h2.update(rf.read())
    ip2_fp = ''
    if ip2_info:
        h3 = hashlib.sha256()
        for name in ip2_info['files']:
            with open(os.path.join(args.ip2region_dir, name), 'rb') as rf:
                h3.update(rf.read())
        ip2_fp = h3.hexdigest()
    extra_fp = h2.hexdigest()

    ver_path = os.path.join(args.out, 'version.json')
    ver = json.load(open(ver_path, encoding='utf-8')) if os.path.exists(ver_path) else {}
    ver['aggregation'] = {
        'method': '血缘分组加权投票 + 人工修正表 + RIR 审计兜底（非字典序优先级）',
        'why_vote': '所有源只提供同一个字段（国家码），是投票适用场景；'
                    '字典序优先级等价于退化权重 (1,0,0,...)，'
                    '且由仅约 6pp 的 RIR 一致率差生成，排序不稳定（2019 快照曾整体倒挂）。',
        'weight_mode': args.weight_mode,
        'weight_description': weight_desc,
        'weights': weights,
        'families': {k: [m for m in v if m in sources] for k, v in FAMILIES.items()},
        'abstain': sorted(ABSTAIN),
        'abstain_reason': 'iptoasn 与 RIR 同源、RIR 本身即基准，参与投票属循环论证，'
                          '会把整体判定锚向注册国；二者仅作审计与最后兜底',
        'domestic_boost': DOMESTIC_BOOST,
        'domestic_boost_note': '国内段（纯真或 RIR 判 CN）给 cz88 家族的显式先验加成，'
                               '可调常量，非数据推导，不把纯真强制置顶',
        'tie_break': '平票按 tag 字典序，保证构建完全可复现',
        'margin_review_threshold': MARGIN_REVIEW,
        'rir_role': 'AUDIT ONLY + last-resort fallback；一致率不再生成任何权重或优先级',
        'source_count': len(sources),
        'ip_sources': list(sources),
        'rir_accuracy_ranking': [{'source': n, 'consistency': acc0['sources'][n]['consistency'],
                                  'benchmark_aligned': n in BENCHMARK_ALIGNED}
                                 for n in audit_rank],
        'corrections': 'corrections.txt，force > 一切；remove 从指定 tag 剔除',
        'rir_benchmark': '五家 RIR delegated（allocated/assigned），注册国口径',
        'rir_files': rir_files,
        'rir_snapshot': args.rir_date or 'see generated_utc',
        'rir_fingerprint': rir_fp,
        'extra_sources_fingerprint': extra_fp,
        'ip2region_fingerprint': ip2_fp,
        'ip2region': ({'repo': 'https://github.com/lionsoul2014/ip2region',
                       'license': 'Apache-2.0 OR MIT',
                       'lineage': '社区数据 + [Data_Updates] Issues + GPS/WIFI 定位等自定义数据',
                       'rows': ip2_info['rows'], 'tags': ip2_info['tags'],
                       'files': ip2_info['files'],
                       'note': '仅参与投票裁决，不并入并集版 cn tag（见 README）'}
                      if ip2_info else None),
        'extra_sources': {k: {'license': v['license'], 'update': v['update'],
                              'description': v['description'], 'rows': v['rows'],
                              'files': v['files']}
                          for k, v in extra_info.items()},
        'review_queue': 'review-queue.csv：源间国家判定不一致的网段，margin 越低越该人工核对',
        'resolved_dat': 'geoip-resolved.dat：加权投票裁决版，国家 tag 互斥；服务 tag 原样保留',
        'priority_dat': 'geoip-resolved-priority.dat：旧字典序优先级版，对 RIR 一致率更高但锚向注册国；'
                        '看重贴近 RIR 注册国口径时选用',
        'union_dat': 'geoip.dat 仍是全部 IP 源的并集，语义与下载链接不变',
        'service_tags': services,
        'resolved_tags': len(entries),
        'resolved_v4_cidrs': sum(1 for cs in entries.values() for _, _, b in cs if b == 32),
        'resolved_v6_cidrs': sum(1 for cs in entries.values() for _, _, b in cs if b == 128),
        'review_rows': nq,
        'low_margin_rows': nlow,
        'correction_rules': ncorr,
        'method_comparison': cmp,
    }
    ver['accuracy'] = acc
    with open(ver_path, 'w', encoding='utf-8') as f:
        json.dump(ver, f, indent=2, ensure_ascii=False)
        f.write('\n')
    for name in ('geoip-resolved.dat', 'geoip-resolved-priority.dat'):
        with open(os.path.join(args.out, name + '.sha256'), 'w', encoding='utf-8') as f:
            f.write('%s  %s\n' % (sha256(os.path.join(args.out, name)), name))

    print('[done] voted: %d tags, %d v4 + %d v6 CIDRs, review rows %d (low-margin %d), %.1fs'
          % (len(entries), ver['aggregation']['resolved_v4_cidrs'],
             ver['aggregation']['resolved_v6_cidrs'], nq, nlow, time.time() - t0),
          file=sys.stderr)
    print('[compare] vote vs lexicographic priority: %d/%d samples differ (%.2f%%)'
          % (cmp['different_country'], cmp['both_labelled'],
             cmp['different_pct_of_both'] or 0), file=sys.stderr)
    print('[accuracy] ' + ', '.join('%s %.2f%%' % (k, v['consistency'])
          for k, v in acc['sources'].items() if v['consistency'] is not None),
          file=sys.stderr)


if __name__ == '__main__':
    main()
