#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-check for the generated geoip.dat files. Standard library only.

Decodes the v2ray GeoIP protobuf wire format, validates every CIDR and
cross-checks the `cn` tag against cn.txt.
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


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else 'geoip.dat'
    entries = parse_geoip_dat(path)
    tags = [t for t, _ in entries]
    assert len(tags) == len(set(tags)), 'duplicate tag (mosdns would overwrite one)'
    total = sum(len(c) for _, c in entries)
    ver = json.load(open('version.json'))
    if os.path.exists('cn.txt') and 'cn' in tags:
        cn_dat = {c for t, cs in entries if t == 'cn' for c, _ in cs}
        cn_txt = {l.strip() for l in open('cn.txt') if l.strip()}
        assert cn_dat == cn_txt, 'cn tag does not match cn.txt (%d vs %d)' % (len(cn_dat), len(cn_txt))
    if len(tags) == len(ver['tags']):
        assert sorted(tags) == sorted(ver['tags']), 'tag list mismatch with version.json'
    else:
        assert set(tags) <= set(ver['tags']), 'unexpected tag'
    print('%s: tags=%d cidrs=%d cn=%s private=%s' %
          (path, len(tags), total, 'cn' in tags, 'private' in tags))
    print('OK')


if __name__ == '__main__':
    main()
