#!/usr/bin/env python3
"""Self-check: parse the generated geoip.dat with a real protobuf decoder."""
import ipaddress
import json
import sys
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

FDP = descriptor_pb2.FileDescriptorProto()
FDP.name, FDP.package, FDP.syntax = 'geoip.proto', 'v2ray.core.app.router', 'proto3'

cidr = FDP.message_type.add(); cidr.name = 'CIDR'
f = cidr.field.add(); f.name, f.number, f.type, f.label = 'ip', 1, f.TYPE_BYTES, f.LABEL_OPTIONAL
f = cidr.field.add(); f.name, f.number, f.type, f.label = 'prefix', 2, f.TYPE_UINT32, f.LABEL_OPTIONAL

geoip = FDP.message_type.add(); geoip.name = 'GeoIP'
f = geoip.field.add(); f.name, f.number, f.type, f.label = 'country_code', 1, f.TYPE_STRING, f.LABEL_OPTIONAL
f = geoip.field.add(); f.name, f.number, f.type, f.label, f.type_name = 'cidr', 2, f.TYPE_MESSAGE, f.LABEL_REPEATED, '.v2ray.core.app.router.CIDR'

lst = FDP.message_type.add(); lst.name = 'GeoIPList'
f = lst.field.add(); f.name, f.number, f.type, f.label, f.type_name = 'entry', 1, f.TYPE_MESSAGE, f.LABEL_REPEATED, '.v2ray.core.app.router.GeoIP'

pool = descriptor_pool.DescriptorPool()
pool.Add(FDP)
GeoIPList = message_factory.GetMessageClass(pool.FindMessageTypeByName('v2ray.core.app.router.GeoIPList'))
msg = GeoIPList()
msg.ParseFromString(open(sys.argv[1] if len(sys.argv) > 1 else 'geoip.dat', 'rb').read())
total = 0
tags = []
for e in msg.entry:
    tags.append(e.country_code)
    for c in e.cidr:
        total += 1
        assert len(c.ip) in (4, 16), 'bad IP length'
        assert c.prefix <= (32 if len(c.ip) == 4 else 128), 'bad prefix'
        ipaddress.ip_network((int.from_bytes(c.ip, 'big'), c.prefix), strict=False)
print('tags=%d cidrs=%d first=%s cn=%s private=%s' %
      (len(tags), total, tags[:5], 'cn' in tags, 'private' in tags))
ver = json.load(open('version.json'))
if len(tags) == len(ver['tags']):
    assert sorted(tags) == sorted(ver['tags']), 'tag list mismatch with version.json'
else:
    assert set(tags) <= set(ver['tags']), 'unexpected tag'
print('OK')
