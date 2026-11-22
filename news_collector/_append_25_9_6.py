# -*- coding: utf-8 -*-
# Fix: strip the malformed block (literal %s), re-append formatted section 25-9.6.
import re, sys

LOG = r'C:/aios/news_collector/_aknews_run.log'
REG = r'C:/aios/news_collector/COLLECT_REGISTER.md'

log = open(LOG, encoding='utf-8', errors='replace').read()
dones = re.findall(r'\[aknews\] DONE ok=(\d+) fail=(\d+) \S*?=(\d+) \S*?=(\d+)s', log)
if not dones:
    print('NO DONE LINE FOUND'); sys.exit(1)
ok, fail, added, secs = dones[-1]
print('parsed from log: ok=%s fail=%s added=%s secs=%s' % (ok, fail, added, secs))

data = open(REG, 'rb').read()
marker = '#### 25-9.6 aknews'.encode('utf-8')
idx = data.find(marker)
assert idx != -1, 'marker not found'
assert data.count(marker) == 1, 'marker not unique: %d' % data.count(marker)

# sanity: the tail we are removing must contain the literal %s bug
tail = data[idx:]
assert b'ok=%s fail=%s' in tail, 'tail does not look like the malformed block'

# also strip any trailing blank lines before marker so we re-append cleanly
clean = data[:idx].rstrip(b'\r\n') + b'\r\n'
with open(REG, 'wb') as f:
    f.write(clean)

section_lines = [
    '#### 25-9.6 aknews 余量终段补采清零（2026-11-17 06:00-06:12，自动席蒋琬）',
    '',
    '- 东财系最后熔断 2026-11-16 23:37，本窗口冷却约 6.5 小时后补采。执行前双重核验：',
    '  清单 _codes_aknews_rem.txt 389 行（LF、零 CR、逐行 6 位数字、无重复）；地面真值',
    '  注册表 974 − 已落盘 585 = 389，与清单逐票一致。',
    '- 执行：单段单源串行，--quota 400，未并发。结果（日志 DONE 行）：ok=%s fail=%s' % (ok, fail),
    '  新增=%s 行 耗时=%ss，389/389 全部成功，**无熔断**。' % (added, secs),
    '- 落盘对账：data/aknews = 974 票，与注册表 974 持平，**aknews 余量清零**；',
    '  _codes_aknews_rem.txt 无需重写（余量 0）。',
    '- 过程备注：运行期间日志文件因 Python stdout 全缓冲延迟刷新，进度以落盘文件数',
    '  （地面真值）跟踪，结束后 DONE 行正常落日志，对账一致。',
    '- 本次未 git 提交（留待主线会话）。',
]
block = '\r\n'.join(section_lines) + '\r\n'
with open(REG, 'ab') as f:
    f.write(block.encode('utf-8'))

# verify
data2 = open(REG, 'rb').read()
crlf2 = data2.count(b'\r\n'); lf2 = data2.count(b'\n')
assert crlf2 == lf2, 'post-append not pure CRLF: %d vs %d' % (crlf2, lf2)
assert data2.count(marker) == 1, 'marker duplicated'
assert ('ok=%s fail=%s' % (ok, fail)).encode('utf-8') in data2
assert b'ok=%s fail=%s' not in data2, 'literal %s still present'
print('APPENDED ok=%s fail=%s added=%s secs=%s ; pure CRLF verified' % (ok, fail, added, secs))
