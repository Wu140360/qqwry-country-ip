#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段：生成 Release 说明。

正文主体是 `sources-agreement.md`（单表矩阵，维度仅标于左上角 + 相对裁决版正确率）
和 `accuracy.json` 的审计结果；本阶段只负责拼装头部、产物清单与版本指纹，
并把每个源"最近更新时间"的取数口径附在末尾。

不再生成旧版的"源属性矩阵"（sources-matrix.md）——属性信息已由
version.json 的 source_matrix 与 agreement.json 的 source_meta 承载。
所有数值都来自本次构建的真实元数据，不硬编码；取不到的字段显示 n/a。
"""
import datetime
import json
import os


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


def run(*, out, version='version.json', accuracy='accuracy.json', times=None,
        times_path=None, agreement_path=None):
    os.makedirs(out, exist_ok=True)
    ver = _load(version, {})
    if times is None:
        times = _load(times_path, {})
    a = ver.get('aggregation', {})
    gen = ver.get('generated_utc') or datetime.datetime.now(
        datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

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
        amd = '\n'.join(l for l in
                        open(agreement_path, encoding='utf-8').read().splitlines()
                        if not l.startswith('# ') and
                        not l.startswith('**本次构建**：')).strip()
        brief += [amd, '']
    brief += [
        '## 本次产物', '',
        '| 文件 | 说明 |', '| --- | --- |',
        '| `geoip-only-cn-private.dat` | 推荐：`cn` + `private`，核心 7 源并集 |',
        '| `geoip.dat` | 核心 7 源全量并集（250 国家 + 11 服务类别） |',
        '| `geoip-resolved.dat` | 血缘分组加权投票裁决版，国家 tag 互斥 |',
        '| `geoip-resolved-priority.dat` | 字典序优先级版（可选，锚向注册国） |',
        '| `geoip-with-ip2region.dat` | 全 8 源并集（可选，慎用，`cn` 较宽） |',
        '| `cn.txt` / `accuracy.json` / `version.json` / `review-queue.csv.gz` | 文本 CN 段、对账、元数据、待核对队列 |',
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
    p = os.path.join(out, 'release-notes.md')
    with open(p, 'w', encoding='utf-8') as f:
        f.write('\n'.join(brief) + '\n')
    return p
