#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""源 2：Loyalsoldier/geoip 的 release/geoip.dat（v2ray protobuf）。

原始格式：GeoIPList protobuf，含国家 tag 与 cloudflare/google/telegram 等
服务类别。拆包：codec.parse_dat 直接得到统一格式 Dataset。
"""
import os
import sys

from ..codec import parse_dat
from ..fetch import curl, download, verify_file
from ..model import SourceSpec

SPEC = SourceSpec(
    name='loyalsoldier', family='maxmind', role='core',
    license='CC BY-SA 4.0', update='weekly (Thursday)',
    description='MaxMind GeoLite2 国家段 + 中国大陆运营商 IP + 服务/CDN 类别',
    lineage='MaxMind GeoLite2',
    repo='https://github.com/Loyalsoldier/geoip',
)

DAT = 'https://cdn.jsdelivr.net/gh/Loyalsoldier/geoip@release/geoip.dat'
DAT_MIRROR = 'https://raw.githubusercontent.com/Loyalsoldier/geoip/release/geoip.dat'
SUM = 'https://cdn.jsdelivr.net/gh/Loyalsoldier/geoip@release/geoip.dat.sha256sum'
FILENAME = 'ls-geoip.dat'
SUM_FILE = 'ls.sha256sum'


def probe(cache_dir):
    """76 字节 sha256sum，避免下载 16 MB dat。"""
    p = os.path.join(cache_dir, SUM_FILE)
    curl(SUM, p, timeout=120)
    return {'sha256': open(p).read().split()[0], 'file': p}


def fetch(cache_dir, probe=None):
    sha = (probe or {}).get('sha256')
    p = download([DAT, DAT_MIRROR], os.path.join(cache_dir, FILENAME))
    if sha:
        verify_file(p, sha)
    return [p]


def parse(cache_dir, valid_cc=None, verbose=True):
    d = parse_dat(os.path.join(cache_dir, FILENAME))
    d.meta.update(name=SPEC.name, family=SPEC.family, files=[FILENAME])
    if verbose:
        print('[loyalsoldier] %d tags / %d CIDRs' % (len(d), d.rows), file=sys.stderr)
    return d
