#!/usr/bin/env python3
"""qqwry-country-ip 流水线包。

    model.py          统一数据格式 Dataset / SourceSpec
    codec.py          v2ray protobuf dat 编解码
    interval.py        区间合并、去重、并集等价断言
    fetch.py           下载/镜像/校验/轻量探针
    sources/           每个数据库源一个适配器（拉取 + 拆包为统一格式）
    stages/            合并去重、投票裁决、产物自检

入口：python3 pipeline.py <command> --help
"""
__version__ = '2.0'
