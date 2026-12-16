#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""源适配器契约与统一格式的磁盘形式。

每个 sources/<name>.py 模块实现三个函数：

    probe(cache_dir) -> dict                 轻量版本探针（可选）
    fetch(cache_dir, probe=None) -> [path]  拉取/拆包前的原始文件下载
    parse(cache_dir, valid_cc=None, verbose=True) -> Dataset | {name: Dataset}

`parse` 的返回值必须是 model.Dataset（或其 dict 子类），也就是统一格式
`{tag: [(bits,start,end)]}`。任何上游特有格式都不得越过这一层。

统一格式落盘（可审计、可复用，不进 CI 主链）：
    python3 pipeline.py normalize --cache cache --out cache/normalized
    生成 <source>.tsv.gz，每行 `tag \\t bits \\t start \\t end`。
"""
import gzip
import os

from ..model import Dataset


def write_normalized(dataset, path):
    """把 Dataset 导出为统一格式 TSV（.gz 自动压缩）。"""
    opener = gzip.open if path.endswith('.gz') else open
    with opener(path, 'wt', encoding='utf-8') as f:
        f.write('# tag\tbits\tstart\tend\n')
        for tag in sorted(dataset):
            for bits, s, e in sorted(dataset[tag]):
                f.write('%s\t%d\t%d\t%d\n' % (tag, bits, s, e))
    return path


def read_normalized(path):
    """从统一格式 TSV 读回 Dataset。"""
    opener = gzip.open if path.endswith('.gz') else open
    out = Dataset()
    with opener(path, 'rt', encoding='utf-8') as f:
        for line in f:
            if not line or line.startswith('#'):
                continue
            tag, bits, s, e = line.rstrip('\n').split('\t')
            out.setdefault(tag, []).append((int(bits), int(s), int(e)))
    return out


def cache_path(cache_dir, name):
    return os.path.join(cache_dir, name)
