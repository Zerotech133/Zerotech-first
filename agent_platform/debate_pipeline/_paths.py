# -*- coding: utf-8 -*-
"""debate_pipeline 公共 path 引导：让模块既可作包导入也可独立脚本运行。

agent_platform 根与 engine/ 都进 sys.path——engine 是 interpreter/llm 的
平铺目录（对齐 test_debate_roles.py 的既有引导方式），d1_debate_quality
在 agent_platform 根。幂等，重复导入无副作用。
"""

import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]


def ensure_platform_on_path():
    for p in (str(PLATFORM), str(PLATFORM / "engine")):
        if p not in sys.path:
            sys.path.insert(0, p)
