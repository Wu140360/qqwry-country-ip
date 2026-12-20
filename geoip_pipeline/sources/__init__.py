#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""源注册表：新增一个数据库 = 加一个适配器模块 + 一条 SourceSpec。

REGISTRY 的 value 是 SourceSpec（静态描述），实际 fetch/parse 由
spec.provider 指向的适配器模块负责。合并、去重、裁决只认统一格式 Dataset，
不认任何上游特有格式。
"""
import collections
import importlib
import os

from ..model import SourceSpec
from . import base, ip2region, loyalsoldier, qqwry, rir, sapics

PROVIDERS = {
    'qqwry': qqwry, 'loyalsoldier': loyalsoldier, 'sapics': sapics,
    'ip2region': ip2region, 'rir': rir,
}

REGISTRY = collections.OrderedDict()
REGISTRY['qqwry'] = qqwry.SPEC
REGISTRY['loyalsoldier'] = loyalsoldier.SPEC
REGISTRY.update(sapics.specs())
REGISTRY['ip2region'] = ip2region.SPEC
REGISTRY['rir'] = rir.SPEC


def provider(spec):
    return PROVIDERS[spec.provider]


def provider_dir(root, prov):
    """每个 provider 一个子目录，便于单独缓存 / 单独失效。"""
    p = os.path.join(root, prov)
    os.makedirs(p, exist_ok=True)
    return p


def probe(spec, root, **kwargs):
    fn = getattr(provider(spec), 'probe', None)
    return fn(provider_dir(root, spec.provider), **kwargs) if fn else {}


def fetch(spec, root, probe=None, **kwargs):
    return provider(spec).fetch(provider_dir(root, spec.provider), probe, **kwargs)


def _provider_specs():
    """provider -> [SourceSpec]，同一 provider 只拉取/解析一次。"""
    g = collections.OrderedDict()
    for spec in REGISTRY.values():
        g.setdefault(spec.provider, []).append(spec)
    return g


def fetch_all(root, probes=None, only=None, **kwargs):
    """按 provider 分组拉取；only 可限定只拉指定 provider。"""
    probes = probes or {}
    out = []
    for prov, specs in _provider_specs().items():
        if only and prov not in only:
            continue
        fn = getattr(PROVIDERS[prov], 'fetch', None)
        if fn:
            out += fn(provider_dir(root, prov), probes.get(prov), **kwargs) or []
    return out


def last_updated_all(root, probes=None, token=None):
    """每个源的最近更新时间 + 口径。返回 {name: {'iso','basis'}}。

    按 provider 调用一次；多源 provider（sapics）用 per_source 把结果拆到各库。
    失败返回 None -> 矩阵显示 n/a，不阻断构建。
    """
    import sys
    probes = probes or {}
    out = {}
    for prov, specs in _provider_specs().items():
        fn = getattr(PROVIDERS[prov], 'last_updated', None)
        if not fn:
            continue
        try:
            r = fn(provider_dir(root, prov), probes.get(prov), token=token)
        except Exception as e:                      # noqa: BLE001
            print('[warn] last_updated failed for %s: %s' % (prov, e),
                  file=sys.stderr)
            r = None
        if not r:
            continue
        if 'per_source' in r:
            out.update(r['per_source'])
        if len(specs) == 1:
            out[specs[0].name] = r
    return out


def load_all(root, valid_cc=None, verbose=True):
    """解析全部可用源为统一格式（每个 provider 只跑一次）。

    Returns (sources, benchmark, info):
        sources   OrderedDict[name -> Dataset]，只含 role in (core, optional)
        benchmark Dataset（RIR），role=benchmark
        info      {name: spec 元数据 + rows/tags/files}
    """
    sources = collections.OrderedDict()
    benchmark = None
    info = {}
    pre = {}
    if valid_cc is None:
        # 先用两个基准源派生合法国家码白名单，避免 RIR/IPtoASN 的 EU/AP
        # 等非国家码混进 tag；解析结果复用，不重复遍历 ipdb / dat。
        from ..model import valid_country_codes
        for prov in ('qqwry', 'loyalsoldier'):
            pre[prov] = PROVIDERS[prov].parse(provider_dir(root, prov),
                                              verbose=verbose)
        valid_cc = valid_country_codes(*pre.values())
    for prov, specs in _provider_specs().items():
        parsed = (pre[prov] if prov in pre else
                  PROVIDERS[prov].parse(provider_dir(root, prov),
                                        valid_cc=valid_cc, verbose=verbose))
        # 单源适配器返回 Dataset；多源 provider（sapics）返回 {name: Dataset}
        items = parsed.items() if len(specs) > 1 else [(specs[0].name, parsed)]
        for src, ds in items:
            if not ds or src not in REGISTRY:
                continue
            spec = REGISTRY[src]
            if spec.role == 'benchmark':
                benchmark = ds
            else:
                sources[src] = ds
            info[src] = dict(spec.as_dict(), rows=ds.rows, tags=len(ds),
                             files=list(ds.meta.get('files', [])))
    return sources, benchmark, info


def families():
    """从注册表派生血缘分组（排除弃权源与基准源）。"""
    fam = collections.OrderedDict()
    for name, spec in REGISTRY.items():
        if spec.role == 'benchmark' or spec.abstain:
            continue
        fam.setdefault(spec.family, []).append(name)
    return fam


def abstain():
    return {n for n, s in REGISTRY.items() if s.abstain}


def core_names():
    return [n for n, s in REGISTRY.items() if s.in_core_union and s.role != 'benchmark']
