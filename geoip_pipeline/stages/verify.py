#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段：产物自检（刻意独立于 codec，避免"用被测实现校验被测实现"）。

解码 v2ray GeoIP protobuf，验证每个 CIDR，交叉核对 cn.txt 与裁决版互斥性。
"""
import ipaddress
import json
import os
import sys

MAGIC = b'\xab\xcd\xefMaxMind.com'  # only used as a reminder: NOT an mmdb file


def read_varint(buf, pos):
    n = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        n |= (b & 0x7f) << shift
        if not b & 0x80:
            return n, pos
        shift += 7
        if shift > 63:
            raise ValueError('varint overflow')


def fields(buf):
    pos, end = 0, len(buf)
    while pos < end:
        key, pos = read_varint(buf, pos)
        num, wire = key >> 3, key & 7
        if wire == 2:
            ln, pos = read_varint(buf, pos)
            yield num, buf[pos:pos + ln]
            pos += ln
        elif wire == 0:
            v, pos = read_varint(buf, pos)
            yield num, v
        else:
            raise ValueError('unexpected wire type %d' % wire)


def parse_geoip_dat(path):
    raw = open(path, 'rb').read()
    assert not raw.startswith(b'\xab\xcd\xef'), 'looks like an mmdb, expected protobuf'
    entries = []
    for num, payload in fields(raw):
        assert num == 1, 'GeoIPList field must be 1'
        tag, cidrs = None, []
        for n2, v in fields(payload):
            if n2 == 1:
                tag = v.decode('ascii')
            elif n2 == 2:
                ip, prefix = None, None
                for n3, v3 in fields(v):
                    if n3 == 1:
                        ip = v3
                    elif n3 == 2:
                        prefix = v3
                    else:
                        raise ValueError('bad CIDR field')
                assert ip is not None and prefix is not None
                bits = 32 if len(ip) == 4 else 128
                assert len(ip) in (4, 16), 'bad IP length'
                assert 0 <= prefix <= bits, 'bad prefix'
                addr = int.from_bytes(ip, 'big')
                assert addr & ((1 << (bits - prefix)) - 1) == 0, 'unaligned network'
                cidrs.append((str(ipaddress.ip_network((addr, prefix), strict=False)), bits))
            else:
                raise ValueError('bad GeoIP field')
        assert tag and all(c in 'abcdefghijklmnopqrstuvwxyz0123456789-' for c in tag), \
            'tag must be lower-case ascii: %r' % tag
        entries.append((tag, cidrs))
    return entries


def country_overlap(entries, bits):
    """裁决版不变量：国家 tag 之间地址不重叠（服务 tag 允许重叠）。"""
    ev = []
    for t, cs in entries:
        if len(t) != 2:
            continue
        for text, b in cs:
            if b != bits:
                continue
            n = ipaddress.ip_network(text)
            s, e = int(n.network_address), int(n.broadcast_address)
            ev.append((s, 1, t)); ev.append((e + 1, -1, t))
    ev.sort()
    active = set(); cur = ev[0][0] if ev else 0; n = 0; i = 0
    while i < len(ev):
        pos = ev[i][0]
        if pos > cur and len(active) >= 2:
            n += pos - cur
        while i < len(ev) and ev[i][0] == pos:
            _, delta, t = ev[i]
            if delta > 0: active.add(t)
            else: active.discard(t)
            i += 1
        cur = pos
    return n


def verify(path, version_path='version.json'):
    entries = parse_geoip_dat(path)
    tags = [t for t, _ in entries]
    assert len(tags) == len(set(tags)), 'duplicate tag (mosdns would overwrite one)'
    total = sum(len(c) for _, c in entries)
    basename = os.path.basename(path)
    resolved = 'resolved' in basename
    is_priority = 'priority' in basename
    is_ip2region_union = 'with-ip2region' in basename
    ver = json.load(open(version_path))
    if not resolved:
        cn_path = os.path.join(os.path.dirname(os.path.abspath(path)), 'cn.txt')
        if os.path.exists(cn_path) and 'cn' in tags and not is_ip2region_union:
            cn_dat = {c for t, cs in entries if t == 'cn' for c, _ in cs}
            cn_txt = {l.strip() for l in open(cn_path) if l.strip()}
            assert cn_dat == cn_txt, 'cn tag does not match cn.txt (%d vs %d)' % (len(cn_dat), len(cn_txt))
        if len(tags) == len(ver['tags']):
            assert sorted(tags) == sorted(ver['tags']), 'tag list mismatch with version.json'
        else:
            assert set(tags) <= set(ver['tags']), 'unexpected tag'
    else:
        ov4 = country_overlap(entries, 32)
        assert ov4 == 0, 'resolved: IPv4 country tags overlap on %d addresses' % ov4
        ov6 = country_overlap(entries, 128)
        assert ov6 == 0, 'resolved: IPv6 country tags overlap on %d addresses' % ov6
        if is_priority:
            assert len(tags) <= ver['aggregation']['resolved_tags'], 'priority tag count too large'
        else:
            assert len(tags) == ver['aggregation']['resolved_tags'], 'resolved tag count mismatch'
        assert set(tags) <= set(ver['tags']), 'resolved introduced a tag absent from union version'
        # 国家 tag 在裁决中可能被更高优先级源完全覆盖而变空，属正常；
        # 但服务/特殊 tag 必须全部保留。
        missing_svc = set(ver['service_tags']) - set(tags)
        assert not missing_svc, 'resolved dropped service tags: %s' % sorted(missing_svc)
    print('%s: tags=%d cidrs=%d cn=%s private=%s%s' %
          (path, len(tags), total, 'cn' in tags, 'private' in tags,
           ' [country tags asserted mutually exclusive]' if resolved else ''))
    print('OK')
    return True


if __name__ == '__main__':
    verify(sys.argv[1] if len(sys.argv) > 1 else 'geoip.dat')
