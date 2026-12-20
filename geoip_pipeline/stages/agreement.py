#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段：数据库两两冲突量 + 每个源相对加权投票裁决版的「正确率」。

口径
----
把每个源的国家标注看成阶梯函数（同一地址取 `sorted(active)[0]`，与
aggregate.decide_vote 的 labels 口径完全一致），用一条全局扫描线：

    both[a][b]     = a、b 同时给出国家标签的地址长度
    conflict[a][b] = both 中两者标签不同的地址长度（这就是"冲突量"）
    冲突率          = conflict / both

裁决版 `geoip-resolved.dat` 作为一个"参考源"加入同一扫描（不是数据库源，
不进两两矩阵），于是：

    一致率(正确率) = 1 - conflict[src][resolved] / both[src][resolved]
    覆盖率          = both[src][resolved] / resolved 覆盖的地址总量

单位：IPv4 为地址数；IPv6 为**等价 /64 数**（地址数 ÷ 2^64），避免 128 位
整数在表格里不可读。

⚠️ 这里的"正确率"是**与投票裁决结果的一致率**，不是绝对地理准确率：
裁决版本身就是由这些源投票产生的，权重高、家族独苗、参与制衡少的源天然
更接近裁决结果（循环性）。它衡量的是"该源与共识的偏离程度"，用途是横向
比较与发现异常源，不能当 ground truth。
"""
import collections
import datetime
import json
import os
import sys

from ..codec import parse_dat
from ..interval import merge_ranges
from ..sources import REGISTRY, load_all
from .aggregate import build_events

REFERENCE = 'geoip-resolved.dat'


def _steps_by_src(sources, resolved, bits):
    """构造与 aggregate.make_events 完全相同口径的 by_src。"""
    by_src = collections.OrderedDict(
        (name, {t: [(b, s, e) for b, s, e in rs if b == bits]
                for t, rs in d.items() if len(t) == 2})
        for name, d in sources.items())
    by_src['__resolved__'] = {
        t: [(b, s, e) for b, s, e in rs if b == bits]
        for t, rs in resolved.items() if len(t) == 2}
    return by_src


def sweep(by_src, bits, ref_name='__resolved__'):
    """返回 (names, both, conflict, totals, only_src, only_ref, ref_total)。"""
    names = list(by_src)
    n = len(names)
    idx = {s: i for i, s in enumerate(names)}
    r = idx[ref_name]
    events = build_events(by_src, bits)
    unit = 1 if bits == 32 else (1 << 64)
    B = [[0.0] * n for _ in range(n)]
    C = [[0.0] * n for _ in range(n)]
    totals = [0.0] * n
    only_src = [0.0] * n            # 源有标签、裁决版无标签
    only_ref = [0.0] * n           # 裁决版有标签、源无标签
    ref_total = 0.0
    lab = [None] * n
    active = collections.defaultdict(set)
    cur = events[0][0] if events else 0
    i = 0
    ne = len(events)
    while i < ne:
        pos = events[i][0]
        if pos > cur:
            L = (pos - cur) / unit if unit != 1 else (pos - cur)
            present = [k for k in range(n) if lab[k] is not None]
            for k in present:
                totals[k] += L
            if lab[r] is not None:
                ref_total += L
                for k in range(n):
                    if k != r and lab[k] is None:
                        only_ref[k] += L
            else:
                for k in present:
                    only_src[k] += L
            for x in range(len(present)):
                a = present[x]
                Ba, Ca, la = B[a], C[a], lab[a]
                for b in present[x + 1:]:
                    Ba[b] += L
                    if la != lab[b]:
                        Ca[b] += L
        # 同位置事件批量处理；只更新受影响的源，避免每批次遍历全部 active
        touched = set()
        while i < ne and events[i][0] == pos:
            _, delta, src, tag = events[i]
            s = active[idx[src]]
            if delta > 0:
                s.add(tag)
            else:
                s.discard(tag)
            touched.add(idx[src])
            i += 1
        # 代表标签口径与 decide_vote 一致：sorted(active)[0]
        for j in touched:
            lab[j] = sorted(active[j])[0] if active[j] else None
        cur = pos
    # 对称补全
    for a in range(n):
        for b in range(a + 1, n):
            B[b][a], C[b][a] = B[a][b], C[a][b]
    return names, B, C, totals, only_src, only_ref, ref_total


def compute(sources, benchmark, resolved, *, verbose=True):
    """sources: {name: Dataset}（8 IP 源）；benchmark: RIR Dataset；resolved: 裁决版 Dataset。"""
    all_src = collections.OrderedDict(sources)
    all_src['rir'] = benchmark
    out = {
        'generated_utc': datetime.datetime.now(datetime.timezone.utc)
                         .strftime('%Y-%m-%dT%H:%M:%SZ'),
        'reference': REFERENCE + '（血缘分组加权投票裁决版，国家 tag 互斥）',
        'units': {'32': 'IPv4 地址数', '128': '等价 /64 数（IPv6 地址数 ÷ 2^64）'},
        'method': '全局扫描线；both=双方均有国家标签，conflict=both 且标签不同；'
                  '同地址代表标签取 sorted(active)[0]，与裁决阶段口径一致',
        'disclaimer': '“正确率”是与投票裁决结果的一致率，非绝对地理准确率；'
                      '裁决由这些源投票产生，权重高/家族独苗的源天然更高（循环性）',
        'versions': {},
    }
    for bits in (32, 128):
        by_src = _steps_by_src(all_src, resolved, bits)
        names, B, C, totals, only_src, only_ref, ref_total = sweep(by_src, bits)
        r = names.index('__resolved__')
        db = [x for x in names if x != '__resolved__']
        pair = {}
        for i, a in enumerate(db):
            for b in db[i + 1:]:
                ia, ib = names.index(a), names.index(b)
                both, cf = B[ia][ib], C[ia][ib]
                pair['%s|%s' % (a, b)] = {
                    'both': round(both), 'conflict': round(cf),
                    'conflict_pct': round(100.0 * cf / both, 4) if both else None,
                }
        vs = {}
        for a in db:
            ia = names.index(a)
            both, cf = B[ia][r], C[ia][r]
            vs[a] = {
                'both': round(both), 'conflict': round(cf),
                'agreement_pct': round(100.0 * (both - cf) / both, 4) if both else None,
                'coverage_of_resolved_pct': round(100.0 * both / ref_total, 4)
                                            if ref_total else None,
                'source_only': round(only_src[ia]), 'resolved_only': round(only_ref[ia]),
                'source_total': round(totals[ia]),
            }
        out['versions'][str(bits)] = {
            'unit': out['units'][str(bits)],
            'databases': db,
            'reference_coverage': round(ref_total),
            'pairwise': pair,
            'vs_resolved': vs,
            'conflict_pct_matrix': [[round(100.0 * C[names.index(a)][names.index(b)] /
                                           B[names.index(a)][names.index(b)], 3)
                                     if B[names.index(a)][names.index(b)] else None
                                     for b in db] for a in db],
            'conflict_amount_matrix': [[round(C[names.index(a)][names.index(b)])
                                        for b in db] for a in db],
        }
        if verbose:
            print('[agreement] v%d: %d databases, ref coverage %s %s'
                  % (bits, len(db), format(round(ref_total), ','),
                     out['units'][str(bits)]), file=sys.stderr)
    return out


def run(*, out, cache=None, resolved_path=None, sources=None, benchmark=None,
        version='version.json', times_path=None):
    os.makedirs(out, exist_ok=True)
    if sources is None:
        sources, benchmark, _ = load_all(cache, verbose=False)
    if resolved_path is None:
        resolved_path = os.path.join(out, REFERENCE)
    resolved = parse_dat(resolved_path)
    data = compute(sources, benchmark, resolved)
    times = {}
    if times_path and os.path.exists(times_path):
        times = json.load(open(times_path, encoding='utf-8'))
    ver = json.load(open(version, encoding='utf-8')) if os.path.exists(version) else {}
    data['source_meta'] = {
        name: {
            'family': REGISTRY[name].family, 'role': REGISTRY[name].role,
            'license': REGISTRY[name].license, 'update': REGISTRY[name].update,
            'repo': REGISTRY[name].repo,
            'weight': ver.get('aggregation', {}).get('weights', {}).get(name),
            'abstain': name in set(ver.get('aggregation', {}).get('abstain', [])),
            'last_updated': (times.get(name) or {}).get('iso'),
            'last_updated_basis': (times.get(name) or {}).get('basis'),
        } for name in data['versions']['32']['databases']
    }
    p = os.path.join(out, 'agreement.json')
    with open(p, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write('\n')
    md = render_markdown(data)
    mp = os.path.join(out, 'sources-agreement.md')
    with open(mp, 'w', encoding='utf-8') as f:
        f.write(md)
    return data, p, mp


def _pct(x):
    return '—' if x is None else '%.2f%%' % x


def _num(x):
    return '—' if x is None else '{:,}'.format(x)


def _short(names):
    """矩阵列名缩写，保持可读。"""
    return {'user_country': 'user', 'server_country': 'server',
            'loyalsoldier': 'ls', 'ip2region': 'ip2r', 'geolite2': 'gl2',
            'iptoasn': 'asn', 'qqwry': 'qq', 'dbip': 'dbip', 'rir': 'rir'}.get(names, names)


def render_markdown(data):
    db = data['versions']['32']['databases']
    v4, v6 = data['versions']['32'], data['versions']['128']
    meta = data.get('source_meta', {})
    lines = [
        '# 数据库两两冲突量 / 相对裁决版的正确率', '',
        '**本次构建**：%s ｜ **参考基准**：`%s`' %
        (data['generated_utc'][:16].replace('T', ' ') + ' UTC', REFERENCE), '',
        '## 1. 每个数据库 vs 加权投票裁决版（正确率）', '',
        '> 下表"正确率" = 该源与 `geoip-resolved.dat` 在国家判定上的一致率，'
        '**不是绝对地理准确率**。裁决版本身由这些源投票产生，权重高、家族独苗的源'
        '天然更接近共识（循环性）；它衡量的是"该源与共识的偏离程度"。', '',
        '| 数据库源 | 血缘/角色 | 最近更新 (UTC) | 正确率 v4 | v4 冲突地址数 | '
        'v4 覆盖率 | 正确率 v6 (/64) | 投票权重 |',
        '| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |',
    ]
    for name in db:
        a, b, m = v4['vs_resolved'][name], v6['vs_resolved'][name], meta.get(name, {})
        t = m.get('last_updated') or ''
        ts = (t[:10] + ' ' + t[11:16]) if 'T' in t else t
        w = m.get('weight')
        weight = '弃权' if m.get('abstain') else ('%.2f' % w if w is not None else '—')
        lines.append('| `%s` | %s · %s | %s | %s | %s | %s | %s | %s |' % (
            name, m.get('family', '—'), m.get('role', '—'), ts or 'n/a',
            _pct(a['agreement_pct']), _num(a['conflict']),
            _pct(a['coverage_of_resolved_pct']), _pct(b['agreement_pct']), weight))

    def matrix(title, values, fmt, note):
        out = ['', title, '', note, '',
               '| | ' + ' | '.join('`%s`' % _short(x) for x in db) + ' |',
               '| --- | ' + ' | '.join('---:' for _ in db) + ' |']
        for i, a in enumerate(db):
            cells = []
            for j in range(len(db)):
                if i == j:
                    cells.append('—')
                else:
                    x = values[i][j] if i < j else values[j][i]
                    cells.append('—' if x is None else fmt(x))
            out.append('| **`%s`** | %s |' % (_short(a), ' | '.join(cells)))
        return out

    lines += matrix('## 2. 两两冲突矩阵：IPv4 冲突率（%）',
                    v4['conflict_pct_matrix'], lambda x: '%.2f' % x,
                    '单元 = 两源**都有国家标签**的地址中判定不一致的比例'
                    '（conflict / both）。`—` 为无共同覆盖。')
    lines += matrix('## 3. 两两冲突矩阵：IPv4 冲突量（百万地址）',
                    v4['conflict_amount_matrix'], lambda x: '%.2f' % (x / 1e6),
                    '单元 = 判定不一致的 IPv4 地址绝对数量 ÷ 10⁶。')
    lines += matrix('## 4. 两两冲突矩阵：IPv6 冲突率（%，等价 /64）',
                    v6['conflict_pct_matrix'], lambda x: '%.2f' % x,
                    'IPv6 以**等价 /64 数**为单位（地址数 ÷ 2⁶⁴）；'
                    '绝对量见 `agreement.json`。')

    # Top 冲突对，方便一眼看到最不一致的组合
    pairs = sorted(v4['pairwise'].items(),
                   key=lambda kv: kv[1]['conflict'] or 0, reverse=True)[:8]
    lines += ['', '## 5. IPv4 冲突量最大的 8 对', '',
              '| 源 A | 源 B | 共同覆盖地址 | 冲突地址 | 冲突率 |',
              '| --- | --- | ---: | ---: | ---: |']
    for key, p in pairs:
        a, b = key.split('|')
        lines.append('| `%s` | `%s` | %s | %s | %s |' %
                     (a, b, _num(p['both']), _num(p['conflict']),
                      _pct(p['conflict_pct'])))
    lines += ['', '## 口径', '',
              '- **共同覆盖 / 冲突**：扫描线逐段取各源代表标签'
              '（同地址 `sorted(active)[0]`，与裁决阶段完全一致）；'
              '双方都有标签才计入分母，标签不同即为冲突。',
              '- **单位**：IPv4 = 地址数；IPv6 = 等价 /64 数（地址数 ÷ 2⁶⁴）。',
              '- **覆盖率** = 该源与裁决版共同标注的地址 ÷ 裁决版覆盖的地址总量。',
              '- **RIR 注册国口径**与"正确率"无关：后者以投票裁决版为参考，'
              '前者只用于 `accuracy.json` 的审计对账。',
              '- 完整逐对数据（含 IPv6 绝对量、source_only / resolved_only）'
              '见 `agreement.json`。', '']
    return '\n'.join(lines)
