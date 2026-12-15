#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Parse the five RIR `delegated` registry files (NRO/RIR statistics format) into
country -> address ranges.

Line format:
    registry|cc|type|start|value|date|status[|opaque-id]
type = ipv4  -> start is the first address, value is the count
type = ipv6  -> start is the prefix, value is the prefix length
cc is the ISO 3166-1 alpha-2 code of the *registrant's* country (registry
country, not physical geolocation) -- see the disclaimer in README.

Only `allocated` / `assigned` records are kept; `available`, `reserved` and
summary/header lines are skipped.
"""
import collections
import ipaddress
import os

VALID = {'allocated', 'assigned'}


def parse_file(path):
    """Yield (cc_lower, bits, start, end)."""
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        for line in f:
            if not line or line[0] in '#%' or '|' not in line:
                continue
            p = line.rstrip('\n').split('|')
            if len(p) < 7 or p[2] not in ('ipv4', 'ipv6') or p[6] not in VALID:
                continue
            cc = p[1].strip().lower()
            if len(cc) != 2 or not cc.isalpha():
                continue
            try:
                if p[2] == 'ipv4':
                    bits = 32
                    start = int(ipaddress.IPv4Address(p[3]))
                    size = int(p[4])
                    if size <= 0 or size > (1 << 32):
                        continue
                else:
                    bits = 128
                    prefix = int(p[4])
                    if not (0 <= prefix <= 128):
                        continue
                    start = int(ipaddress.IPv6Address(p[3])) >> (128 - prefix) << (128 - prefix)
                    size = 1 << (128 - prefix)
                end = start + size - 1
                if end >= (1 << bits):
                    continue
            except (ValueError, ipaddress.AddressValueError):
                continue
            yield cc, bits, start, end


def load_dir(d, valid_cc=None):
    """Load every delegated-* file in d. Return {cc: [(bits,start,end)]}.

    valid_cc: optional set of ISO 3166-1 alpha-2 codes. RIR files use a few
    non-country cc values (EU, ZZ, UK, AP...); when a whitelist is given, only
    real country codes already present in the other sources are kept, so the
    RIR fallback can never invent a new tag.
    """
    import sys
    out = {}
    skipped = collections.Counter()
    files = sorted(f for f in os.listdir(d) if f.startswith('delegated-')
                   and not f.endswith(('.md5', '.txt')))
    for name in files:
        n = 0
        for cc, bits, s, e in parse_file(os.path.join(d, name)):
            if valid_cc is not None and cc not in valid_cc:
                skipped[cc] += 1
                continue
            out.setdefault(cc, []).append((bits, s, e))
            n += 1
        print('[rir] %-38s %8d records' % (name, n), file=sys.stderr)
    if skipped:
        print('[rir] skipped non-ISO cc: %s' % dict(skipped), file=sys.stderr)
    return out, files
