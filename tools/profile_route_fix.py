# -*- coding: utf-8 -*-
"""profile_route_fix.py — 慢链路整改（10.8.0.5:11434 → 天枢云端）

本单 t_0f5a966c（OPS1 王基）：67 个 profile 主模型路由指向 10.8.0.5 慢链路（实测 176s/次调用），
整改为与快派 14 席完全一致的云端主 + 本机 fallback。

用法：
  python tools/profile_route_fix.py --dry-run    # 预览将改动的文件（不写盘）
  python tools/profile_route_fix.py --apply      # 执行：备份 + 改 base_url/default/api_key
  python tools/profile_route_fix.py --check      # 复核：剩余慢派数量（期望 0）

只改 C:/Users/t/.hermes/profiles/<name>/config.yaml 的 model: 段三行：
  base_url  -> https://www.tianshullm.cn:13083/v1
  default   -> deepseek-v4-flash
  api_key   -> <从快派参考 profile 读取的共享 key>
local_fallback 块原样保留；.env / 用户级环境变量一概不动；每个改动文件生成 .bak-<日期> 备份。

幂等：--apply 重复执行不产生重复备份、不重复改写。
"""
import argparse
import datetime
import glob
import os
import re
import shutil
import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

PROFILES_ROOT = r'C:\Users\t\.hermes\profiles'
CLOUD_URL = 'https://www.tianshullm.cn:13083/v1'
CLOUD_MODEL = 'deepseek-v4-flash'
SLOW_URL = 'http://10.8.0.5:11434/v1'
SLOW_MODEL = 'qwen3.8:27b'
REF_FAST_PROFILE = 'zhangsong'   # 共享 key 的来源（15 快派同 key，sha 已核）
# 已快派且当前有任务依赖、本单禁动的 8 席（防御性白名单，本来也不会匹配慢派条件）
PROTECTED = {'zhangsong', 'ops1', 'arch1', 'd1', 'tianfeng', 'zhaoyun', 'guanyu', 'huangzhong'}

_MODEL_BLOCK_RE = re.compile(r'^model:\s*\n(.*?)(?=^[A-Za-z_]+\s*:|\Z)', re.M | re.S)


def load_yaml_block(path):
    """返回 (model_block_text, 是否慢派)。只解析 model: 顶层块。"""
    with open(path, encoding='utf-8') as f:
        txt = f.read()
    m = _MODEL_BLOCK_RE.search(txt)
    if not m:
        return None, False
    block = m.group(1)
    # model 块内的 base_url/default/api_key（只匹配缩进两级、不在 local_fallback 子块内的行）
    base_url = re.search(r'^  base_url:\s*(\S+)', block, re.M)
    default = re.search(r'^  default:\s*(\S+)', block, re.M)
    is_slow = bool(base_url and base_url.group(1).rstrip('/').startswith('http://10.8.0.5'))
    return block, is_slow


def cloud_key():
    """从参考快派 profile 读共享 key；找不到则中止（不硬编码密钥）。"""
    ref = os.path.join(PROFILES_ROOT, REF_FAST_PROFILE, 'config.yaml')
    m = re.search(r'^  api_key:\s*["\']?([^"\'\s]+)', open(ref, encoding='utf-8').read(), re.M)
    if not m or m.group(1) in ('ollama', ''):
        raise SystemExit(f'FATAL: 参考快派 {REF_FAST_PROFILE} 无有效 api_key，中止')
    return m.group(1)


def classify():
    """返回 (slow_list, fast_list, no_model_list, protected_list, unswitchable)。"""
    slow, fast, no_model, protected, unswitchable = [], [], [], [], []
    for cfg in sorted(glob.glob(os.path.join(PROFILES_ROOT, '*', 'config.yaml'))):
        name = os.path.basename(os.path.dirname(cfg))
        block, is_slow = load_yaml_block(cfg)
        if name in PROTECTED:
            protected.append(name)
        if block is None:
            no_model.append(name)
        elif is_slow:
            # 可切判定：有 api_key 行（哪怕是 ollama）且 provider 不是纯 ollama 缺 key 场景
            txt = open(cfg, encoding='utf-8').read()
            has_api_key = bool(re.search(r'^  api_key:\s*\S', txt, re.M))
            provider_ollama_only = bool(re.search(r'^  provider:\s*ollama', txt, re.M)) and not has_api_key
            if provider_ollama_only:
                unswitchable.append(cfg)
            else:
                slow.append(cfg)
        else:
            fast.append(name)
    return slow, fast, no_model, protected, unswitchable


def edit_file(path, key):
    """改 model 块三行；返回 (是否改动, 改动行数)。幂等：已是云端则跳过。"""
    with open(path, encoding='utf-8') as f:
        txt = f.read()
    block, is_slow = load_yaml_block(path)
    if not is_slow:
        return False, 0
    # 逐行替换 model 块内的顶层三行（base_url/default/api_key），local_fallback 不动
    lines = txt.splitlines(keepends=True)
    changed = 0
    in_model = False
    for i, ln in enumerate(lines):
        if re.match(r'^model:\s*$', ln):
            in_model = True
            continue
        if in_model and re.match(r'^[A-Za-z_]+:\s*$', ln):
            break  # 离开 model 顶层块
        if not in_model:
            continue
        if re.match(r'^  base_url:\s*' + re.escape(SLOW_URL) + r'\s*$', ln):
            lines[i] = f'  base_url: {CLOUD_URL}\n'
            changed += 1
        elif re.match(r'^  default:\s*' + re.escape(SLOW_MODEL) + r'\s*$', ln):
            lines[i] = f'  default: {CLOUD_MODEL}\n'
            changed += 1
        elif re.match(r'^  api_key:\s*["\']?ollama["\']?\s*$', ln):
            lines[i] = f'  api_key: "{key}"\n'
            changed += 1
    if changed == 0:
        return False, 0
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(''.join(lines))
    return True, changed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--apply', action='store_true')
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()
    if sum([args.dry_run, args.apply, args.check]) != 1:
        raise SystemExit('必须且只能指定一个动作：--dry-run / --apply / --check')

    slow, fast, no_model, protected, unswitchable = classify()
    print(f'profile 总数: {len(slow) + len(fast) + len(no_model) + len(unswitchable)} | 慢派: {len(slow)} | '
          f'已快派: {len(fast)} | 无 model 块: {len(no_model)} | 不可切(provider=ollama 缺key): {len(unswitchable)} | '
          f'禁动白名单(8): {len(protected)}')
    if args.check:
        print(f'--check 结果: 剩余慢派 = {len(slow)} （期望 0；不可切保留 {len(unswitchable)}）')
        if slow:
            for c in slow:
                print('  仍慢:', os.path.basename(os.path.dirname(c)))
            raise SystemExit(1)
        for c in unswitchable:
            print('  保留(不可切):', os.path.basename(os.path.dirname(c)))
        print('OK: 可切慢派全部走云端主路由')
        return

    if args.dry_run:
        print(f'--dry-run: 将改动 {len(slow)} 个 config.yaml（base_url/default/api_key 三行）')
        for c in slow:
            print('  ', os.path.basename(os.path.dirname(c)))
        if unswitchable:
            print(f'--dry-run: 保留 {len(unswitchable)} 个不可切（provider=ollama 且无 api_key，切云端即坏）:')
            for c in unswitchable:
                print('  ', os.path.basename(os.path.dirname(c)))
        return

    # --apply
    key = cloud_key()
    date = datetime.date.today().strftime('%Y%m%d')
    done, backed = 0, 0
    targets = slow + unswitchable  # unswitchable 也备份（只备不改），保证回滚面完整
    for path in targets:
        bak = path + f'.bak-{date}'
        if not os.path.exists(bak):
            shutil.copy2(path, bak)
            backed += 1
    for path in slow:
        changed, n = edit_file(path, key)
        if changed:
            done += 1
        else:
            print('  WARN 未产生改动(疑似已快):', os.path.basename(os.path.dirname(path)))
    print(f'--apply 完成: 改动 {done} 个文件, 新建备份 {backed} 个 (.bak-{date})')
    # apply 后立即自检
    slow2, *_ = classify()
    print(f'--apply 后复核: 剩余可切慢派 = {len(slow2)} （期望 0）')
    if slow2:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
