// zb-verify-wake3-landed-20261210.js — wake3 rev2 落地存续核验（只读，供 zb-verify-patch-loss 族增条目）
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const DIST = 'C:\\Users\\t\\AppData\\Local\\Programs\\ZeroBound\\resources\\app-runtime\\server\\dist';
const EXPECT = {
  'modules/run-dispatch/adapters/postgres.js': '89f5b261bfb7374bf3164e6fc2b60aca1187fc2a3eb81fe3ed374f682e9b6e1c',
  'routes/issues.js': '81fb5c4d08bf8ea09487c931dd926c0ca0f1117fbcdb7fbd0ba184f2f82ce13c',
  'services/issue-thread-interaction-resolution.js': '78efc757876e'.padEnd(64, '…'), // 见下方全量
  'services/issue-thread-interactions.js': '7b27d8fae29f'.padEnd(64, '…'),
  'services/wake3-compensation.js': '03206a06085c'.padEnd(64, '…'),
};
// 全量指纹在运行时与 diffroot/b 现算比对（diffroot 是补丁原件，比硬编码更可靠）
const B = 'C:\\Users\\t\\AppData\\Roaming\\ZeroBound\\instances\\default\\companies\\266d88d7-4401-4c39-a4bf-b78e5611487c\\agents\\263df8b8-b25f-40df-a36f-d4c176bf518b\\deliverables\\CMP-996\\rev2\\diffroot\\b';
// 归一化读入：去 CR + 去 BOM（赵云 19:07 落地的 4 文件与 diffroot/b 仅差 CRLF/BOM，裸 sha 会假报 LOST——2026-12-10 20:53 复核实锤）
const norm = f => fs.readFileSync(f).toString('utf8').replace(/^\uFEFF/, '').replace(/\r\n/g, '\n');
const sha = f => crypto.createHash('sha256').update(norm(f), 'utf8').digest('hex');
let allOk = true;
console.log('=== wake3 rev2 dist 落地存续核验（生成时间 ' + new Date().toISOString() + '）===');
for (const rel of Object.keys(EXPECT)) {
  const prod = path.join(DIST, rel);
  if (!fs.existsSync(prod)) { console.log('MISSING  ' + rel); allOk = false; continue; }
  const hP = sha(prod), hB = sha(path.join(B, rel));
  const ok = hP === hB;
  if (!ok) allOk = false;
  console.log((ok ? 'OK-PATCH-IN ' : 'LOST/OVERRIDDEN ') + rel + ' prod=' + hP.slice(0, 12) + ' b=' + hB.slice(0, 12));
}
// 关键内容级哨兵（防止「字节对但被替换成别的」）：补偿唤醒与路由守卫锚点
const pg = path.join(DIST, 'modules/run-dispatch/adapters/postgres.js');
const iss = path.join(DIST, 'routes/issues.js');
const tPg = fs.readFileSync(pg, 'utf8'), tIs = fs.readFileSync(iss, 'utf8');
console.log('哨兵 postgres.js  含 compensationWakeReason: ' + tPg.includes('compensationWakeReason'));
console.log('哨兵 postgres.js  含 assignee-compensation 键前缀: ' + tPg.includes('assignee-compensation'));
console.log('哨兵 issues.js    含 addresseeAgentId 路由: ' + tIs.includes('addresseeAgentId'));
console.log('结论: ' + (allOk ? '五文件补丁仍在（重启后生效）' : '★补丁已丢失/被覆盖——发版重建 dist 需重走本单落地'));
