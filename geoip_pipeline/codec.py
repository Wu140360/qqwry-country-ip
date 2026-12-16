#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2ray / mosdns GeoIP protobuf 编解码（纯标准库手写 wire format）。

app/router/routercommon/common.proto:
    message CIDR     { bytes ip = 1; uint32 prefix = 2; }
    message GeoIP    { string country_code = 1; repeated CIDR cidr = 2; }
    message GeoIPList{ repeated GeoIP entry = 1; }
"""
import collections

from .model import Dataset


def _varint(n):
    out = bytearray()
    while n > 0x7f:
        out.append((n & 0x7f) | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def _bytes_field(num, payload):
    return _varint((num << 3) | 2) + _varint(len(payload)) + payload


def _varint_field(num, value):
    return _varint(num << 3) + _varint(value)


def _cidr_msg(network_int, prefix, bits):
    return _bytes_field(1, network_int.to_bytes(bits // 8, 'big')) + _varint_field(2, prefix)


def _geoip_msg(tag, cidrs):
    out = bytearray(_bytes_field(1, tag.encode('ascii')))
    for network, prefix, bits in cidrs:
        out += _bytes_field(2, _cidr_msg(network, prefix, bits))
    return bytes(out)


def write_geoip_dat(path, entries):
    """entries: iterable of (tag, [(network_int, prefix, bits), ...])"""
    buf = bytearray()
    for tag, cidrs in entries:
        buf += _bytes_field(1, _geoip_msg(tag, cidrs))
    with open(path, 'wb') as f:
        f.write(buf)


def fields(raw):
    """Decode protobuf fields of a length-delimited message into (num, payload)."""
    pos = 0
    while pos < len(raw):
        key = 0
        shift = 0
        while True:
            b = raw[pos]
            pos += 1
            key |= (b & 0x7f) << shift
            if b < 0x80:
                break
            shift += 7
        num, wire = key >> 3, key & 7
        if wire == 2:
            n = 0
            shift = 0
            while True:
                b = raw[pos]
                pos += 1
                n |= (b & 0x7f) << shift
                if b < 0x80:
                    break
                shift += 7
            yield num, raw[pos:pos + n]
            pos += n
        elif wire == 0:
            n = 0
            shift = 0
            while True:
                b = raw[pos]
                pos += 1
                n |= (b & 0x7f) << shift
                if b < 0x80:
                    break
                shift += 7
            yield num, n
        else:
            raise ValueError('unsupported wire type %d' % wire)


def parse_dat(path):
    """拆包一个上游 dat 文件为统一格式 Dataset。"""
    raw = open(path, 'rb').read()
    out = Dataset()
    for num, payload in fields(raw):
        if num != 1:
            raise ValueError('bad GeoIPList field %d' % num)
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
                if ip is None or prefix is None:
                    raise ValueError('incomplete CIDR')
                bits = 32 if len(ip) == 4 else 128
                if len(ip) not in (4, 16) or not (0 <= prefix <= bits):
                    raise ValueError('bad CIDR %r /%d' % (ip, prefix))
                start = int.from_bytes(ip, 'big')
                nets.append((bits, start, start + (1 << (bits - prefix)) - 1))
            else:
                raise ValueError('bad GeoIP field %d' % n2)
        if not tag:
            raise ValueError('missing country_code')
        out.setdefault(tag, []).extend(nets)
    return out
