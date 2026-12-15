#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Build a country-only, IPv4+IPv6 GeoIP dataset from nmgliangwei/qqwry.ipdb
(an IPIP.net "ipdb" file that also supports IPv6).

Only the ISO 3166-1 country_code field is kept; province / city / district /
ISP / owner-domain records are dropped. Output is the v2ray GeoIP protobuf
format (geoip.dat), which is what mosdns loads as a geoip data provider.

Pure Python standard library, no third-party dependency.

Usage:
    python3 build.py --input qqwry.ipdb --out .
"""
import argparse
import collections
import datetime
import hashlib
import ipaddress
import json
import os
import struct
import sys
import time

# --------------------------------------------------------------------------
# v2ray / mosdns GeoIP protobuf (app/router/routercommon/common.proto):
#   message CIDR     { bytes ip = 1; uint32 prefix = 2; }
#   message GeoIP    { string country_code = 1; repeated CIDR cidr = 2; }
#   message GeoIPList{ repeated GeoIP entry = 1; }
# Hand-writing the wire format keeps this script dependency-free.
# --------------------------------------------------------------------------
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
    ip = network_int.to_bytes(bits // 8, 'big')
    return _bytes_field(1, ip) + _varint_field(2, prefix)


def _geoip_msg(tag, cidrs, bits_list):
    out = bytearray(_bytes_field(1, tag.encode('ascii')))
    for (network, prefix), bits in zip(cidrs, bits_list):
        out += _bytes_field(2, _cidr_msg(network, prefix, bits))
    return bytes(out)


def write_geoip_dat(path, entries):
    """entries: iterable of (tag, [(network_int, prefix, bits), ...])"""
    buf = bytearray()
    for tag, cidrs in entries:
        buf += _bytes_field(1, _geoip_msg(tag, [(n, p) for n, p, _ in cidrs],
                                         [b for _, _, b in cidrs]))
    with open(path, 'wb') as f:
        f.write(buf)


# --------------------------------------------------------------------------
# RFC special-use / private networks, used for the `private` tag.
# The upstream "保留地址" / "未分配地址" blocks are extremely fragmented in
# IPv6; a compact standard list keeps the dat small and deterministic.
# --------------------------------------------------------------------------
PRIVATE = [
    '0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8',
    '169.254.0.0/16', '172.16.0.0/12', '192.0.0.0/24', '192.0.2.0/24',
    '192.168.0.0/16', '198.18.0.0/15', '198.51.100.0/24',
    '203.0.113.0/24', '224.0.0.0/4', '240.0.0.0/4',
    '::/128', '::1/128', '64:ff9b::/96', '100::/64', '2001::/23',
    '2001:db8::/32', 'fc00::/7', 'fe80::/10', 'ff00::/8',
]


def private_cidrs():
    out = []
    for s in PRIVATE:
        net = ipaddress.ip_network(s)
        out.append((int(net.network_address), net.prefixlen, net.max_prefixlen))
    return out


# --------------------------------------------------------------------------
# IPDB reader (IPIP.net format, IPv4 + IPv6 in one 128-bit binary trie)
# --------------------------------------------------------------------------
class IPDB(object):
    def __init__(self, path):
        with open(path, 'rb') as f:
            raw = f.read()
        meta_len = struct.unpack_from('>I', raw, 0)[0]
        self.meta = json.loads(raw[4:4 + meta_len].decode('utf-8'))
        self.data = raw[4 + meta_len:]
        self.node_count = self.meta['node_count']
        self.node_end = self.node_count * 8
        if len(self.data) != self.meta['total_size']:
            raise ValueError('ipdb size mismatch: truncated download?')
        if self.meta.get('ip_version', 1) & 2 == 0:
            raise ValueError('upstream ipdb has no IPv6 data')
        fields = self.meta['fields']
        lang_off = next(iter(self.meta['languages'].values()))
        self.ci = lang_off + fields.index('country_code')
        if 'country_name' in fields:
            self.ni = lang_off + fields.index('country_name')
        else:
            self.ni = -1
        self._cache = {}

    def resolve(self, ptr):
        v = self._cache.get(ptr)
        if v is None:
            r = ptr - self.node_count + self.node_end
            size = struct.unpack_from('>H', self.data, r)[0]
            parts = self.data[r + 2:r + 2 + size].decode('utf-8').split('\t')
            code = parts[self.ci] if len(parts) > self.ci else ''
            name = parts[self.ni] if self.ni >= 0 and len(parts) > self.ni else ''
            v = (code.strip().upper(), name)
            self._cache[ptr] = v
        return v

    def country_ranges(self):
        """Walk the whole trie. Yield (tag, bits, start, end).

        IPv4 records live under ::ffff:0:0/96 (the first 80 bits are 0 and the
        next 16 are 1); they are emitted as native 32-bit ranges.
        Records without an ISO country code (未分配地址 / 保留地址 / regional
        labels) are skipped: country-only means country-only.
        """
        data, nc = self.data, self.node_count
        v4 = collections.defaultdict(list)
        v6 = collections.defaultdict(list)
        # (node, prefix_bits, depth); prefix_bits holds `depth` MSB-aligned bits
        stack = [(0, 0, 0)]
        while stack:
            node, pfx, depth = stack.pop()
            if depth >= 128:
                continue
            base = pfx << 1
            for bit in (0, 1):
                v = struct.unpack_from('>I', data, node * 8 + bit * 4)[0]
                np, nd = base | bit, depth + 1
                if v > nc:                       # leaf -> data pointer
                    code, _ = self.resolve(v)
                    if not (len(code) == 2 and code.isalpha()):
                        continue
                    tag = code.lower()
                    full = np << (128 - nd)
                    if nd >= 96 and (full >> 32) == 0xffff:
                        start, size, bits = full & 0xffffffff, 1 << (32 - (nd - 96)), 32
                    else:
                        start, size, bits = full, 1 << (128 - nd), 128
                    (v4 if bits == 32 else v6)[tag].append((start, start + size - 1))
                elif v < nc:                     # internal node; v == nc is "no data"
                    stack.append((v, np, nd))
        return v4, v6


def merge_ranges(ranges):
    if not ranges:
        return []
    ranges.sort()
    out = []
    cs, ce = ranges[0]
    for s, e in ranges[1:]:
        if s <= ce + 1:
            ce = max(ce, e)
        else:
            out.append((cs, ce))
            cs, ce = s, e
    out.append((cs, ce))
    return out


def range_to_cidrs(start, end, bits):
    """Smallest set of aligned CIDRs covering [start, end]."""
    while start <= end:
        by_align = (start & -start) if start else 1 << (bits - 1)
        by_remain = 1 << ((end - start + 1).bit_length() - 1)
        size = min(by_align, by_remain)
        yield start, bits - size.bit_length() + 1
        start += size


def collect(tag_ranges, bits):
    out = collections.OrderedDict()
    for tag in sorted(tag_ranges):
        cidrs = []
        for s, e in merge_ranges(tag_ranges[tag]):
            cidrs.extend((n, p) for n, p in range_to_cidrs(s, e, bits))
        out[tag] = cidrs
    return out


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', default='qqwry.ipdb')
    ap.add_argument('--out', default='.')
    ap.add_argument('--upstream', default='https://github.com/nmgliangwei/qqwry.ipdb')
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    t0 = time.time()

    db = IPDB(args.input)
    build = db.meta['build']
    print('[info] upstream build: %s (epoch %d)' %
          (datetime.datetime.fromtimestamp(build, datetime.timezone.utc).isoformat(), build),
          file=sys.stderr)
    v4, v6 = db.country_ranges()
    print('[info] raw ranges: v4=%d v6=%d countries=%d in %.1fs' %
          (sum(len(x) for x in v4.values()), sum(len(x) for x in v6.values()),
           len(set(v4) | set(v6)), time.time() - t0), file=sys.stderr)

    c4, c6 = collect(v4, 32), collect(v6, 128)
    tags = sorted(set(c4) | set(c6) | {'private'})
    priv = private_cidrs()
    p4 = [(n, p, 32) for n, p, _ in priv if _ == 32]
    p6 = [(n, p, 128) for n, p, _ in priv if _ == 128]

    def entries(only_cn_private=False):
        wanted = ('cn', 'private') if only_cn_private else None
        for tag in tags:
            if wanted and tag not in wanted:
                continue
            cidrs = ([(n, p, 32) for n, p in c4.get(tag, [])] +
                     [(n, p, 128) for n, p in c6.get(tag, [])])
            if tag == 'private':
                cidrs = p4 + p6
            yield tag, cidrs

    files = {}
    for name, flag in [('geoip.dat', False), ('geoip-only-cn-private.dat', True)]:
        path = os.path.join(args.out, name)
        write_geoip_dat(path, entries(flag))
        files[name] = path
        print('[ok] %-30s %10d bytes' % (name, os.path.getsize(path)), file=sys.stderr)

    # Plain-text CN list, handy for mosdns ip_set / other tools.
    cn_txt = os.path.join(args.out, 'cn.txt')
    with open(cn_txt, 'w', encoding='utf-8') as f:
        for n, p in c4.get('cn', []):
            f.write('%s/%d\n' % (ipaddress.IPv4Address(n), p))
        for n, p in c6.get('cn', []):
            f.write('%s/%d\n' % (ipaddress.IPv6Address(n), p))
    files['cn.txt'] = cn_txt

    ver = {
        'source': args.upstream,
        'source_build': build,
        'source_build_utc': datetime.datetime.fromtimestamp(build, datetime.timezone.utc)
                            .strftime('%Y-%m-%dT%H:%M:%SZ'),
        'generated_utc': datetime.datetime.now(datetime.timezone.utc)
                         .strftime('%Y-%m-%dT%H:%M:%SZ'),
        'countries': len(tags) - 1,
        'v4_cidrs': sum(len(x) for x in c4.values()),
        'v6_cidrs': sum(len(x) for x in c6.values()),
        'tags': tags,
        'files': {k: {'size': os.path.getsize(v), 'sha256': sha256(v)}
                  for k, v in files.items()},
    }
    with open(os.path.join(args.out, 'version.json'), 'w', encoding='utf-8') as f:
        json.dump(ver, f, indent=2, ensure_ascii=False)
        f.write('\n')
    # SHA256SUMS covers only files committed to git, so a fresh clone can
    # verify it without downloading the big geoip.dat from the release.
    with open(os.path.join(args.out, 'SHA256SUMS'), 'w', encoding='utf-8') as f:
        for k in ('geoip-only-cn-private.dat', 'cn.txt'):
            f.write('%s  %s\n' % (sha256(files[k]), k))
    with open(os.path.join(args.out, 'geoip.dat.sha256'), 'w', encoding='utf-8') as f:
        f.write('%s  geoip.dat\n' % sha256(files['geoip.dat']))
    print('[done] %d countries, %d v4 + %d v6 CIDRs, %.1fs' %
          (len(tags) - 1, ver['v4_cidrs'], ver['v6_cidrs'], time.time() - t0),
          file=sys.stderr)


if __name__ == '__main__':
    main()
