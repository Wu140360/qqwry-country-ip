#!/usr/bin/env python3
"""流水线阶段：merge（并集去重）→ aggregate（投票裁决）→ verify（自检）。"""
from . import aggregate, merge, verify  # noqa: F401
