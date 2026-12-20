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

四维两两矩阵：**单一表格、两级表头**，行列头都是数据库名；
行 = 源 A × 版本（每源两行），列 = 源 B × 场景（每源两列），
四个维度（国内·IPv4 / 国外·IPv4 / 国内·IPv6 / 国外·IPv6）由
行列头组合定位，每格只给一个数字「冲突率 (冲突量)」，无任何表格嵌套。
分段以**裁决版国家标签**划分：
`cn` = 国内，其它国家标签 = 国外；裁决版未标注国家的地址段不进入四维
矩阵（但仍计入全量 pairwise 与 vs_resolved）。

单位：IPv4 为地址数；IPv6 为**等价 /64 数**（地址数 ÷ 2^64），避免 128 位
整数在表格里不可读。冲突量展示时按"百万"缩放。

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
from ..sources import REGISTRY, load_all
from .aggregate import build_events

REFERENCE = 'geoip-resolved.dat'
SCENES = ('cn', 'non-cn')          # 国内 / 国外（以裁决版国家标签划分）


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


def _accumulate(B, C, present, lab, L):
    """把一段长度 L 的 both/conflict 累计进上三角矩阵。"""
    for x in range(len(present)):
        a = present[x]
        Ba, Ca, la = B[a], C[a], lab[a]
        for b in present[x + 1:]:
            Ba[b] += L
            if la != lab[b]:
                Ca[b] += L


def sweep(by_src, bits, ref_name='__resolved__'):
    """返回 (names, B, C, B4, C4, totals, only_src, only_ref, ref_total)。

    B4/C4: {scene: 上三角 both/conflict 矩阵}，scene 由裁决版标签决定。
    """
    names = list(by_src)
    n = len(names)
    idx = {s: i for i, s in enumerate(names)}
    r = idx[ref_name]
    events = build_events(by_src, bits)
    unit = 1 if bits == 32 else (1 << 64)
    zeros = lambda: [[0.0] * n for _ in range(n)]  # noqa: E731
    B, C = zeros(), zeros()
    B4 = {s: zeros() for s in SCENES}
    C4 = {s: zeros() for s in SCENES}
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
            scene = None
            if lab[r] is not None:
                ref_total += L
                scene = 'cn' if lab[r] == 'cn' else 'non-cn'
                for k in range(n):
                    if k != r and lab[k] is None:
                        only_ref[k] += L
            else:
                for k in present:
                    only_src[k] += L
            _accumulate(B, C, present, lab, L)
            if scene:
                _accumulate(B4[scene], C4[scene], present, lab, L)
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
    def sym(B_, C_):
        for a in range(n):
            for b in range(a + 1, n):
                B_[b][a], C_[b][a] = B_[a][b], C_[a][b]
    sym(B, C)
    for s in SCENES:
        sym(B4[s], C4[s])
    return names, B, C, B4, C4, totals, only_src, only_ref, ref_total


def compute(sources, benchmark, resolved, *, verbose=True):
    """sources: {name: Dataset}（8 IP 源）；benchmark: RIR Dataset；resolved: 裁决版 Dataset。"""
    all_src = collections.OrderedDict(sources)
    all_src['rir'] = benchmark
    out = {
        'generated_utc': datetime.datetime.now(datetime.timezone.utc)
                         .strftime('%Y-%m-%dT%H:%M:%SZ'),
        'reference': REFERENCE + '（血缘分组加权投票裁决版，国家 tag 互斥）',
        'units': {'32': 'IPv4 地址数', '128': '等价 /64 数（IPv6 地址数 ÷ 2^64）'},
        'scenes': {'cn': '国内（裁决版标签 cn）',
                   'non-cn': '国外（裁决版其它国家标签）'},
        'method': '全局扫描线；both=双方均有国家标签，conflict=both 且标签不同；'
                  '同地址代表标签取 sorted(active)[0]，与裁决阶段口径一致；'
                  '四维矩阵按裁决版国家标签分段，裁决版未标注段不计入',
        'disclaimer': '“正确率”是与投票裁决结果的一致率，非绝对地理准确率；'
                      '裁决由这些源投票产生，权重高/家族独苗的源天然更高（循环性）',
        'versions': {},
    }
    sweeps = {}
    for bits in (32, 128):
        by_src = _steps_by_src(all_src, resolved, bits)
        sweeps[bits] = sweep(by_src, bits)
        names, B, C, B4, C4, totals, only_src, only_ref, ref_total = sweeps[bits]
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

    # 四维逐对数据：{pair: {'cn|32': {...}, 'non-cn|32': {...}, ...}}
    db = out['versions']['32']['databases']
    pw4 = {}
    for i, a in enumerate(db):
        for b in db[i + 1:]:
            key = '%s|%s' % (a, b)
            pw4[key] = {}
            for bits in (32, 128):
                names, _, _, B4, C4 = sweeps[bits][:5]
                ia, ib = names.index(a), names.index(b)
                for scene in SCENES:
                    both, cf = B4[scene][ia][ib], C4[scene][ia][ib]
                    pw4[key]['%s|%d' % (scene, bits)] = {
                        'both': round(both), 'conflict': round(cf),
                        'conflict_pct': round(100.0 * cf / both, 4) if both else None,
                    }
    out['pairwise4'] = pw4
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


def _pair_cell(d, scene, bits):
    """一格 = 冲突率 (冲突量)，纯数字；维度由列头给出。"""
    x = d.get('%s|%d' % (scene, bits), {})
    p, c = x.get('conflict_pct'), x.get('conflict')
    rate = '—' if p is None else '%.2f%%' % p
    if c is None:
        amount = '—'
    elif c >= 1e12:
        amount = '%.1fT' % (c / 1e12)
    elif c >= 1e9:
        amount = '%.1fG' % (c / 1e9)
    else:
        amount = '%.1fM' % (c / 1e6)
    return '%s (%s)' % (rate, amount)


def _pair_row(data, a, b):
    d = (data['pairwise4'].get('%s|%s' % (a, b)) or
         data['pairwise4'].get('%s|%s' % (b, a)) or {})
    return [_pair_cell(d, s, bits) for s, bits in
            (('cn', 32), ('non-cn', 32), ('cn', 128), ('non-cn', 128))]


def _matrix_table(data, db):
    """单一表格：行列头都是数据库名，两级表头把四维摊开。

    行 = 源 A × 版本（每源两行：v4 / v6，源名 rowspan=2）
    列 = 源 B × 场景（每源两列：国内 / 国外，源名 colspan=2）
    每个 <td> 只有一个数字，无内嵌表格、无字符画线。
    """
    # 预取 36 对的四维值
    vals = {}
    for i, a in enumerate(db):
        for b in db[i + 1:]:
            vals[(a, b)] = vals[(b, a)] = _pair_row(data, a, b)
    lines = [
        '<table>',
        '<thead>',
        # 第一层表头：列头为 9 个数据库名（与上个版本矩阵行列一致）
        '<tr><th rowspan="2">源A ＼ 源B<br>v4/v6 ↓ · 国内/国外 →</th>' +
        ''.join('<th colspan="2"><code>%s</code></th>' % _short(b) for b in db) +
        '</tr>',
        # 第二层表头：每个源 B 下分 国内 / 国外
        '<tr>' + ''.join('<th>国内</th><th>国外</th>' for _ in db) + '</tr>',
        '</thead>',
        '<tbody>',
    ]
    for a in db:
        for vi, ver in enumerate(('v4', 'v6')):
            cells = []
            for b in db:
                if a == b:
                    cells += ['—', '—']
                else:
                    v = vals[(a, b)]
                    # v4 行取 [国内v4, 国外v4]，v6 行取 [国内v6, 国外v6]
                    cells += [v[2 * vi], v[2 * vi + 1]]
            head = ('<th rowspan="2"><code>%s</code></th>' % _short(a)) if vi == 0 else ''
            lines.append('<tr>%s<th>%s</th>%s</tr>' %
                         (head, ver, ''.join('<td>%s</td>' % c for c in cells)))
    lines += ['</tbody>', '</table>']
    return lines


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

    lines += [
        '', '## 2. 两两冲突矩阵（国内/国外 × IPv4/IPv6）', '',
        '**只有一个表格**：行列头都是数据库名（与矩阵版一致），'
        '用两级表头把四维摊开 —— 行 = 源 A × `v4/v6`（每源两行），'
        '列 = 源 B × `国内/国外`（每源两列），维度写在表头里。'
        '每个单元格只显示一个数字「冲突率 (冲突量)」，**没有表格嵌套**，'
        '也不是一行一个源对。冲突率 = 两源都有国家标签且标签不同的比例'
        '（conflict / both）；冲突量：v4 = IPv4 地址数，v6 = 等价 /64 数，'
        '按 M/G/T 自适应缩放（1M=10⁶、1G=10⁹、1T=10¹²）。', '',
    ]
    lines += _matrix_table(data, db)
    lines.append('')

    # 最近更新时间口径（主表有该列，必须给出口径）
    bases = collections.OrderedDict()
    for name in db:
        basis = (meta.get(name) or {}).get('last_updated_basis')
        if basis:
            bases.setdefault(basis, []).append(name)
    lines += ['', '## 口径', '',
              '- **共同覆盖 / 冲突**：扫描线逐段取各源代表标签'
              '（同地址 `sorted(active)[0]`，与裁决阶段完全一致）；'
              '双方都有标签才计入分母，标签不同即为冲突。',
              '- **国内/国外分段**：以**裁决版** `geoip-resolved.dat` 的国家标签为准，'
              '`cn` 为国内、其它国家为国外；裁决版未标注国家的地址段不进入四维表，'
              '但仍计入全量 pairwise 与第 1 节正确率。',
              '- **单位**：IPv4 = 地址数；IPv6 = 等价 /64 数（地址数 ÷ 2⁶⁴）；'
              '冲突量按 M/G/T（10⁶/10⁹/10¹²）自适应缩放显示。',
              '- **覆盖率** = 该源与裁决版共同标注的地址 ÷ 裁决版覆盖的地址总量。',
              '- **RIR 注册国口径**与"正确率"无关：后者以投票裁决版为参考，'
              '前者只用于 `accuracy.json` 的审计对账。', '']
    if bases:
        lines += ['### 最近更新时间口径', '',
                  '各源上游没有统一时间戳，按各自最可靠的信号取：', '']
        for basis, names in bases.items():
            lines.append('- `%s`：%s' % (basis, ', '.join('`%s`' % n for n in names)))
        lines.append('')
    lines += ['- 完整逐对数据（四维 both / 冲突量 / 冲突率、全量 pairwise、'
              'source_only / resolved_only）见 `agreement.json`。', '']
    return '\n'.join(lines)
