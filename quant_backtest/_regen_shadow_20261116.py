# -*- coding: utf-8 -*-
"""一次性修复：重生成 2026-11-16 影子台账。

背景：2026-11-16 当日首跑六腿 error（事件缓存缺失），缓存修复后的
正常版本被 18:36（PoolDailyPipeline 数据同步后）的另一次运行以 error
内容覆盖，此后未被重写。缓存 sig_events_market_v3_20251117_20261116
现已存在且判不 stale，可干净重生成。

实现：复用 shadow_ab.daily() 同一代码路径（单一事实源，不复制逻辑），
仅对 time.strftime("%Y%m%d") 做最小拦截——真实结果等于今天真实日期时
改返回 20261116，其余格式/日期全部透传，不影响 datetime 元数据。
"""

import time

_orig_strftime = time.strftime
_REGEN_DATE = "20261116"


def _patched_strftime(fmt, *args, **kwargs):
    real = _orig_strftime(fmt, *args, **kwargs)
    if fmt == "%Y%m%d" and real == "20261120":
        return _REGEN_DATE
    return real


time.strftime = _patched_strftime

import shadow_ab  # noqa: E402  (需在补丁之后导入)

if __name__ == "__main__":
    shadow_ab.daily()
