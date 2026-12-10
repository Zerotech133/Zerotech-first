// zb-wake3-land-20261210.js — A0 批准后 dist 落地执行器（wake3 rev2 五文件 + 断言）
// 前置：关羽双线复审 PASS + 黄忠仲裁 + 助理签字 + 老田 A0 批（本轮指令）
// 动作：备份生产 4 文件 → 覆盖/新增 5 文件 → sha256 断言 → 迁移 0383 应用生产库 → pg_indexes 验证
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { Client } = require(path.join('C:', 'Users', 't', 'AppData', 'Local', 'Programs', 'ZeroBound', 'resources', 'app-runtime', 'node_modules', 'pg'));

const DIST = 'C:\\Users\\t\\AppData\\Local\\Programs\\ZeroBound\\resources\\app-runtime\\server\\dist';
const B = 'C:\\Users\\t\\AppData\\Roaming\\ZeroBound\\instances\\default\\companies\\266d88d7-4401-4c39-a4bf-b78e5611487c\\agents\\263df8b8-b25f-40df-a36f-d4c176bf518b\\deliverables\\CMP-996\\rev2\\diffroot\\b';
const A = path.join(path.dirname(B), 'a');
const TS = '20261210-A0wake3';
const FILES = [
  'modules/run-dispatch/adapters/postgres.js',
  'routes/issues.js',
  'services/issue-thread-interaction-resolution.js',
  'services/issue-thread-interactions.js',
  'services/wake3-compensation.js', // 新增文件
];
const MAP_FILES = FILES.filter(f => f !== 'services/wake3-compensation.js');

const sha = f => crypto.createHash('sha256').update(fs.readFileSync(f)).digest('hex');

(async () => {
  // 0) 前置断言：生产当前 == diffroot/a（回滚态基线）
  for (const rel of MAP_FILES) {
    const prod = path.join(DIST, rel);
    if (!fs.existsSync(prod)) throw new Error('MISSING prod file: ' + rel);
    const hA = sha(path.join(A, rel)), hP = sha(prod);
    if (hA !== hP) throw new Error(`PRECHECK FAIL ${rel}: prod ${hP.slice(0,12)} != baseline ${hA.slice(0,12)}（生产不是回滚态基线，中止）`);
  }
  console.log('PRECHECK OK: 生产 4 文件 == diffroot/a 基线');

  // 1) 备份（时间戳目录，含 wake3-compensation.js 缺席标记）
  const backupDir = path.join(DIST, '..', 'dist-backup-' + TS);
  fs.mkdirSync(backupDir, { recursive: true });
  for (const rel of FILES) {
    const src = path.join(DIST, rel);
    const dst = path.join(backupDir, rel);
    fs.mkdirSync(path.dirname(dst), { recursive: true });
    if (fs.existsSync(src)) fs.copyFileSync(src, dst);
    else fs.writeFileSync(dst + '.ABSENT-BEFORE-LAND', 'file did not exist before wake3 landing');
  }
  console.log('BACKUP OK ->', backupDir);

  // 2) 落地：覆盖 4 + 新增 1
  for (const rel of FILES) {
    const src = path.join(B, rel), dst = path.join(DIST, rel);
    fs.mkdirSync(path.dirname(dst), { recursive: true });
    fs.copyFileSync(src, dst);
  }

  // 3) 断言：生产 == diffroot/b
  let ok = true;
  for (const rel of FILES) {
    const hB = sha(path.join(B, rel)), hP = sha(path.join(DIST, rel));
    const line = (hB === hP ? 'LAND-OK ' : 'LAND-FAIL ') + rel + ' ' + hP.slice(0, 16);
    console.log(line);
    if (hB !== hP) ok = false;
  }
  if (!ok) throw new Error('LAND ASSERT FAIL');

  // 4) 迁移 0383 → 生产库（连接参数一律经环境变量注入；口令不得硬编码/入库）
  //    必备：ZB_PG_PASSWORD（或 PGPASSWORD）；缺省即安全失败，不回落任何默认口令。
  const pgHost = process.env.ZB_PG_HOST || '127.0.0.1';
  const pgPort = Number(process.env.ZB_PG_PORT || 54329);
  const pgUser = process.env.ZB_PG_USER || 'zerobound';
  const pgDb = process.env.ZB_PG_DB || 'zerobound';
  const pgPassword = process.env.ZB_PG_PASSWORD || process.env.PGPASSWORD;
  if (!pgPassword) {
    throw new Error('缺少数据库口令：请以环境变量 ZB_PG_PASSWORD（或 PGPASSWORD）注入后重试；脚本拒绝使用硬编码口令连接。');
  }
  const c = new Client({ host: pgHost, port: pgPort, user: pgUser, database: pgDb, password: process.env.ZB_PG_PASSWORD || process.env.PGPASSWORD });
  await c.connect();
  const IDX = 'agent_wakeup_requests_assignee_compensation_idempotency_uq';
  const exist = await c.query('select count(*)::int n from pg_indexes where indexname=$1', [IDX]);
  if (exist.rows[0].n === 0) {
    const sqlBody = fs.readFileSync('C:\\Users\\t\\AppData\\Roaming\\ZeroBound\\instances\\default\\companies\\266d88d7-4401-4c39-a4bf-b78e5611487c\\agents\\263df8b8-b25f-40df-a36f-d4c176bf518b\\deliverables\\CMP-996\\staging-20261210\\0383_wake3_assignee_compensation_wakeup_uq.sql', 'utf8');
    await c.query(sqlBody);
    console.log('MIGRATION 0383 APPLIED to prod 54329');
  } else {
    console.log('MIGRATION 0383 already present, skip');
  }
  const after = await c.query('select indexdef from pg_indexes where indexname=$1', [IDX]);
  console.log('INDEX VERIFY:', after.rows[0] ? after.rows[0].indexdef.slice(0, 160) : 'MISSING!');
  await c.end();
  console.log(ok && after.rows[0] ? 'ALL DONE — dist 落地 + 迁移完成（生效须重启 app-runtime，未代重启）' : 'PARTIAL — 见上方 FAIL 行');
})().catch(e => { console.error('ABORT:', e.message); process.exit(1); });
