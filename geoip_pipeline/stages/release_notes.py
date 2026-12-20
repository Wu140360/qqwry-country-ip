#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段：生成 Release 说明 + 每个数据库源的信息对比矩阵 / 最近更新时间。

输入：
    version.json   含 source_matrix（build 阶段写回）、aggregation（权重/指纹）
    accuracy.json  RIR 对账一致率
    cache/upstream_times.json   check 阶段采集的各源最近更新时间与口径

输出：
    sources-matrix.md   纯矩阵 + 口径说明（同时作为 Release 资产上传）
    release-notes.md    完整 Release 说明（gh release edit --notes-file）

所有数值都来自本次构建的真实元数据，不硬编码；取不到的字段显示 n/a。
"""
import datetime
import json
import os

from ..sources import REGISTRY


def _iso_short(s):
    """统一显示成 'YYYY-MM-DD HH:MM UTC' 或 'YYYY-MM-DD'。"""
    if not s:
        return 'n/a'
    s = s.rstrip('Z')
    return (s[:10] + ' ' + s[11:16] + ' UTC') if 'T' in s else s[:10]


def _load(path, default):
    if path and os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    return default


def _rows_for(name, matrix, ver, acc):
    """从 version.json 的多个位置尽力凑出 rows / tags。"""
    m = (matrix or {}).get(name, {})
    if m.get('rows') is not None:
        return m['rows'], m.get('tags')
    a = ver.get('aggregation', {})
    if name == 'ip2region' and a.get('ip2region'):
        return a['ip2region'].get('rows'), a['ip2region'].get('tags')
    # 旧版 version.json 没有 source_matrix：能确认的只有行数，标签数未知
    ex = a.get('extra_sources', {}).get(name)
    if ex:
        return ex.get('rows'), None
    s = ver.get('sources', {}).get(name)
    if s and 'rows' in s:
        return s['rows'], s.get('tags')
    return None, None


def build_matrix(ver, acc, times):
    """返回 (markdown 表格行列表, 口径说明列表)。"""
    matrix = ver.get('source_matrix', {})
    a = ver.get('aggregation', {})
    weights = a.get('weights', {})
    abstain = set(a.get('abstain', []))
    consistency = {k: v.get('consistency') for k, v in
                   (acc.get('sources') or {}).items()}
    header = ('| 数据库源 | 血缘 / 角色 | 上游更新频率 | 最近更新 (UTC) | 行数 | 标签 | '
              'RIR 一致率 | 投票权重 | 核心并集 | 许可 |')
    sep = '| --- | --- | --- | --- | ---: | ---: | ---: | ---: | :---: | --- |'
    lines = [header, sep]
    bases = {}
    for name, spec in REGISTRY.items():
        t = (times or {}).get(name) or {}
        m = (matrix or {}).get(name, {})
        rows, tags = _rows_for(name, matrix, ver, acc)
        c = consistency.get(name)
        w = weights.get(name)
        fam = m.get('family', spec.family)
        role = m.get('role', spec.role)
        freq = m.get('update', spec.update)
        lic = m.get('license', spec.license)
        core = '✅' if spec.in_core_union else '—'
        if name in abstain:
            weight = '弃权'
        elif w is not None:
            weight = '%.2f' % w
        else:
            weight = '—'
        label = '[%s](%s)' % (name, spec.repo)
        lines.append('| %s | %s · %s | %s | %s | %s | %s | %s | %s | %s | %s |' % (
            label, fam, role, freq, _iso_short(t.get('iso')),
            '{:,}'.format(rows) if rows is not None else 'n/a',
            tags if tags is not None else 'n/a',
            ('%.2f%%' % c) if c is not None else 'n/a',
            weight, core, lic))
        if t.get('basis'):
            bases.setdefault(t['basis'], []).append(name)
    notes = ['- **最近更新时间口径**（不同源的上游没有统一时间戳，按各自最可靠的信号取）：']
    for basis, names in bases.items():
        notes.append('  - `%s`：%s' % (basis, ', '.join('`%s`' % n for n in names)))
    notes += [
        '- `n/a` 表示本次未能取得该上游的时间戳，不影响构建。',
        '- **RIR 一致率** = 与五家 RIR `delegated`（allocated/assigned，注册国口径）'
        '在 20 万固定种子 IPv4 样本上的一致比例，只是审计/横向参考，'
        '不是物理位置准确率，也不用于生成权重。',
        '- `iptoasn` 与 `rir` 跟基准同源或本身即基准，参与投票属循环论证，故弃权；'
        '`ip2region` 只进可选全并集与裁决，不进核心 `cn` tag。',
    ]
    return lines, notes


def run(*, out, version='version.json', accuracy='accuracy.json', times=None,
        times_path=None, agreement_path=None):
    os.makedirs(out, exist_ok=True)
    ver = _load(version, {})
    acc = _load(accuracy, {})
    if times is None:
        times = _load(times_path, {})
    lines, notes = build_matrix(ver, acc, times)
    a = ver.get('aggregation', {})
    gen = ver.get('generated_utc') or datetime.datetime.now(
        datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

    matrix_md = '\n'.join([
        '# 数据库源信息对比矩阵', '',
        '本次构建：%s' % _iso_short(gen), '',
        *lines, '', '## 口径说明', '', *notes, '',
    ])
    with open(os.path.join(out, 'sources-matrix.md'), 'w', encoding='utf-8') as f:
        f.write(matrix_md)

    brief = [
        '# Multi-source country GeoIP（滚动更新）', '',
        '**本次构建**：%s ｜ **核心并集源**：%d ｜ **参与投票源**：%d ｜ '
        '**标签**：%d（%d 国家 + %d 服务类别）'
        % (_iso_short(gen), ver.get('source_count', 0),
           a.get('source_count', 0), len(ver.get('tags', [])),
           ver.get('countries', 0), len(ver.get('service_tags', []))), '',
        'mosdns 直接替换自带 geoip 用 `geoip-only-cn-private.dat`；'
        '按国家分流且在意唯一归属时用 `geoip-resolved.dat`。'
        '格式与下载链接保持向后兼容。', '',
    ]
    # 主体：两两冲突量 + 相对裁决版的正确率（agreement 阶段产物）
    if agreement_path is None:
        agreement_path = os.path.join(out, 'sources-agreement.md')
    if os.path.exists(agreement_path):
        amd = open(agreement_path, encoding='utf-8').read().strip()
        # 去掉独立文件的一级标题，正文已有标题
        amd = '\n'.join(l for l in amd.splitlines()
                        if not l.startswith('# ') and
                        not l.startswith('**本次构建**：')).strip()
        brief += [amd, '']
    brief += [
        '## 附录：源属性矩阵', '',
        matrix_md.replace('# 数据库源信息对比矩阵', '### 数据库源信息对比矩阵', 1)
                 .replace('## 口径说明', '#### 口径说明', 1),
        '## 本次产物', '',
        '| 文件 | 说明 |', '| --- | --- |',
        '| `geoip-only-cn-private.dat` | 推荐：`cn` + `private`，核心 7 源并集 |',
        '| `geoip.dat` | 核心 7 源全量并集（250 国家 + 11 服务类别） |',
        '| `geoip-resolved.dat` | 血缘分组加权投票裁决版，国家 tag 互斥 |',
        '| `geoip-resolved-priority.dat` | 字典序优先级版（可选，锚向注册国） |',
        '| `geoip-with-ip2region.dat` | 全 8 源并集（可选，慎用，`cn` 较宽） |',
        '| `cn.txt` / `accuracy.json` / `version.json` / `review-queue.csv.gz` | 文本 CN 段、对账、元数据、待核对队列 |',
        '| `sources-matrix.md` | 附录属性矩阵的独立文件 |',
        '| `sources-agreement.md` / `agreement.json` | 两两冲突矩阵、相对裁决版正确率 |', '',
        '## 版本指纹', '',
        '| 项 | 值 |', '| --- | --- |',
        '| qqwry build | `%s` |' % ver.get('sources', {}).get('qqwry.ipdb', {}).get('build', 'n/a'),
        '| Loyalsoldier sha256 | `%s` |' %
            ver.get('sources', {}).get('Loyalsoldier/geoip', {}).get('sha256', 'n/a')[:16],
        '| RIR 基准 | `%s` |' % a.get('rir_fingerprint', 'n/a')[:16],
        '| sapics CSV | `%s` |' % a.get('sapics_fingerprint', 'n/a')[:16],
        '| ip2region blob | `%s` |' % a.get('ip2region_cache_key', 'n/a')[:16], '',
        '> 本说明每次上游变化后自动重建；数据许可与署名见仓库 README。',
    ]
    with open(os.path.join(out, 'release-notes.md'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(brief) + '\n')
    return os.path.join(out, 'release-notes.md'), os.path.join(out, 'sources-matrix.md')
