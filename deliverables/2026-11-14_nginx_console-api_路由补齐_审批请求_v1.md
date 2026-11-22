# nginx `console-api` 路由补齐 · 审批请求（D9）

> **状态：草案，未执行。** 冻结期（2026-11-14 ~ 11-16 首跑观察窗）内只产出本文档，不改配置、不 reload、不碰容器。
> 执行前置：周一 09:36 观察窗四份日志全部 PASS 后，由老田逐项勾选本文 §9 再动。
> 对应审计方案：`docs/2026-11-14_全项目代码审计与研发方案_v2.md` §8 风险 R3、§9 待拍板第 3 项。
> 契约来源：`portal/test_console_contract.py`（K-ORG-182，218 行，未改动）。

## 修订记录

| 版本 | 时间 | 内容 |
|---|---|---|
| v1.0 | 2026-11-14 15:00 | 首版（五要素 + §4.4 三组对照实测） |
| **v1.1** | 2026-11-14 15:15 | 按裁定归档**执行方向 A**（沿用契约现状）+ 补三项增强：§4.5 写端点语义标注、§4.6 鉴权口径对照表、§4.2 护栏注释入块。§8 增 D9 暂缓条件 |
| **v1.2** | 2026-11-14 15:40 | 诸葛亮确认 v1.1 并自我纠正"40+ 次"估算（实为 96/87）。新增 §10.1 立项前必须确认的三件事（G1+G2 解析语义试测、G3 先确认 8787 是否消费 token、worktree 改造独立立项）；未推送数 16→17 |
| **v1.3** | 2026-11-14 16:45 | **自纠第二处计数错误**：`96 处 proxy_pass` 实为 **89 条指令**（96 含 6 注释 + 1 `proxy_pass_request_body`）；补 §10 上游分布表（去重 **16 个**，非"7 处"）；收益表述改为"单点化"而非"96→7" |

**已裁定（诸葛亮，2026-11-14）**：批 D9；鉴权**选 A**（不加 `auth_request`，沿用契约现状）；窗口**周一 21:00 后**；回滚**自动，事后报**。

选 A 的理由（记录在案，避免日后反复）：C 方案"读端点放行、写端点加门"的前置假设是写端点危险，但 `pulse/act`、`alerts/act` 在 Hermes 侧无实现记录；且在 8787 前加门后 Hermes 收到的身份仍是 `laotian`，**门只保护了 nginx 层面，不是业务层面**——加一道可能永不触发的门，换来的是"已保护"的假安全感。

---

## 0. 一句话结论

`location = /console` 已经存在且已指向 8787；**真正缺的是整个 `/console-api/` 段**——13 条 Hermes connector 端点一条路由都没有，请求落到 portal 根静态处理，契约测试在 `_upstream()` 的第一步 `assert loc is not None` 就断（"无 nginx 路由"）。补齐需新增 **2 个 location 块、约 16 行**，不改任何现有块。

---

## 1. 目标

| # | 目标 | 可验证 |
|---|---|---|
| G1 | 13 条白名单端点经 `/console-api/api/*` 反代到 8787，且剥离 `/console-api` 前缀 | 契约测试 `test_console_and_connector_paths_are_explicitly_routed_to_8787` 转 PASS |
| G2 | 白名单外 `/console-api/*` 一律 404（不泄漏、不误转） | 冒烟 + 契约 fallback 断言 |
| G3 | 不向 Hermes 透传 Portal token | 契约断言 `X-Portal-Token ""` |
| G4 | 现有 `/api/*`→8091、`/console`→8787 行为零变化 | 契约 `test_portal_api_stays_on_8091` 仍 PASS + 冒烟回归 |

非目标：不改 Hermes 侧代码、不改 `console.html`、不动 8787 服务、不改鉴权体系。

---

## 2. 范围

**改：** `portal/nginx.conf` 唯一文件，在 `location = /console { ... }`（第 1324-1330 行）之后插入 2 个块。

**不改：** 其余 1380 行一行不动；`/hermes/`、`/legion-api/`、`/api/` 全局段、静态 404 正则（第 97 行）全部保持原样。

**不在本单内：** D10（chanlun 金测 4 例）、D11（`basis` 双格式）、卖出冷却、生成侧 T2 闸门——各自独立拍板，不打包。

---

## 3. 现状证据（2026-11-14 14:55 只读核对）

| 项 | 实测值 |
|---|---|
| 文件 | `portal/nginx.conf`，66,997 字节，1,389 行，最后改动 `3e8c8d7ea`（11-10） |
| 基线 sha256 | `58c70b8dfebe92a8a2bab5af3baeeeea72b53f81f7f81ece0d9ba7a4ed6e6c19` |
| `location = /console` | 存在，第 1324 行，`rewrite ^/console$ /static/console.html break;` → 8787 ✅ |
| `/console-api/` 段 | **不存在**（全文件 `console` 仅 3 处命中：1315 注释、1324、1326） |
| 现有 token 口径对照 | 第 1018 行 `/legion-api/` 是**透传** `$http_x_portal_token` + `auth_request`；本单要求**清空** `""` 且契约不要求 `auth_request` |
| 契约测试 | 218 行；依赖 `HERMES_CONSOLE_SOURCE` 的 5 例未设则 skip，不 fail |

**缺口定位（不是"少写了一条路由"，是整段缺失）：** 13 条端点 = `purify/overview`、`pulse/state`、`pulse/act`、`alerts/queue`、`alerts/act`、`observe/state`、`execution/health`、`tickets/open`、`evolution/summary`、`gate/checkpoint`、`brief/latest`、`brief/list`、`event/agent_shadow_daily`。

---

## 4. 变更草案

### 4.1 插入位置

`portal/nginx.conf` 第 1330 行 `location = /console { ... }` 右花括号之后、第 1331 行"/推送中台(8097)"注释之前。

### 4.2 配置块（草案，未落盘）

```nginx
    # 2026-11-14 D9：Hermes connector 白名单反代（契约：portal/test_console_contract.py）
    # ★ 改这一块之前必须先跑：python -m pytest portal/test_console_contract.py -q
    #   出现 2 passed 才算改对（另有 5 例 skip 属设计，不需要 HERMES_CONSOLE_SOURCE）。
    #   2026-11-14 实测反例：把下行 location 写成 ^~ 前缀，白名单 13/13 掉到 0/13，
    #   且日志无任何报错，只表现为全 404 —— 静默失效。别凭肉眼判断"看着像对的"。
    # ⚠️ 三条约束，改动前先读：
    #   1) 本块必须是「正则 ~」，绝不能写 ^~ —— ^~ 前缀优先于正则，白名单会静默失效（全 404）；
    #   2) 兜底块必须是「普通前缀」，同样不能加 ^~，否则连白名单也一起被吃掉。
    #   3) 正则 location 按出现顺序首个匹配生效，本块须留在静态 404 正则（第 97 行）之前无冲突区。
    location ~ ^/console-api(/api/(?:purify/overview|pulse/state|pulse/act|alerts/queue|alerts/act|observe/state|execution/health|tickets/open|evolution/summary|gate/checkpoint|brief/latest|brief/list|event/agent_shadow_daily))$ {
        set $h host.docker.internal;
        rewrite ^/console-api(/api/.*)$ $1 break;
        proxy_set_header X-Portal-Proxy "1";
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Portal-User "laotian";
        # 契约要求：connector 不得向 Hermes 透传 Portal token（与 /legion-api 的透传口径相反）
        proxy_set_header X-Portal-Token "";
        proxy_pass http://$h:8787;
        proxy_connect_timeout 3s;
        proxy_read_timeout 60s;
    }
    # 白名单外一律拒绝（含 /console-api/api/flow/rerun —— 重跑走 8091 /api/flow/rerun）
    location /console-api/ { return 404; }
```

### 4.3 为什么这样写（逐条对应契约断言）

| 契约断言 | 本块对应 |
|---|---|
| `loc[0] == "~"` 且 `loc[1].startswith("^/console-api(/api/")` | `location ~ ^/console-api(/api/(?:...))$` |
| `re.fullmatch(loc[1], path)` 匹配 13 条 | 端点用 `(?:a\|b\|...)` 全量枚举，非模糊前缀 |
| `rewrite ^/console-api(/api/.*)$ $1 break;` | 逐字符一致（Hermes 只接 `/api/*`） |
| `proxy_set_header X-Portal-Token "";` | 已在内，且与第 1018 行透传口径显式相反 |
| `_upstream(path) == 8787` | `proxy_pass http://$h:8787;` 沿用既有 `set $h` + 变量写法 |
| `/console-api/api/flow/rerun`、`/console-api/unknown` → `/console-api/` 且 `return 404` | 兜底块 |
| `/api/execution/health` 仍 → 8091 | 本块只匹配 `/console-api/` 前缀，不触及 `/api/` |

### 4.4 草案自检（已实测，2026-11-14 冻结期内）

**方法：** 把上节配置注入 `portal/nginx.conf` 的**临时副本** `C:\Temp\nginx_d9_draft.conf`（保留原 CRLF，1389/1389 行），再用**真契约测试代码**（`import` 该模块、改写其 `NGINX` 全局指向副本）执行断言。**`portal/nginx.conf` 全程未改**，跑前跑后 sha256 均为 `58c70b8d…6e6c19`。

**三组对照（证明校验不是恒真）：**

| 场景 | 配置形态 | 契约主案 | 命中 8787 |
|---|---|---|---|
| S0 | 原样，无 `/console-api/` 块（**当前生产**） | **FAIL**「缺少独立 Hermes connector 路由」 | 0/13 |
| S1 | 白名单写成 `^~` 前缀（顺序陷阱） | **FAIL** | 0/13 |
| S2 | 草案：正则 `~` 白名单 + 普通前缀兜底 | **PASS** | **13/13** |

**结论三条，均为实测而非推断：**

1. 缺口是真的：S0 在第一步 `assert loc is not None` 就断，13 条端点命中 0。
2. **`^~` 陷阱是真的**：同一份白名单改成 `^~` 后从 13/13 掉到 0/13 —— 前缀修饰符压过正则，白名单整段静默失效。这是本单最容易写错的地方，写错后**看起来"加了路由"但全 404**。
3. 草案逐路径核对：13 条端点全部 `up=8787` 且 `fullmatch=True`；`/console-api/api/flow/rerun`、`/console-api/api/unknown`、`/console-api/unknown` 三条均落到 `/console-api/` 且 `return 404`；回归项 `/api/health`→8091、`/api/execution/health`→8091、`/console`→8787 全部不变。

> S1 的存在也说明：R4（顺序陷阱）不是"小心点就行"的礼貌提醒，而是**有实测失败记录**的配置级陷阱。日后任何人改这两个块，§5.1 那条 pytest 必须重跑。

**v1.1 复核（15:20）：** §4.2 的块加了 3 行护栏注释后，重新从**本文档自身**抽出该 fenced 块（23 行 / 1,824 字节）注入临时副本执行——不是另写一份等价配置，而是同一串字节。结果：两条主案 PASS、13/13 命中 8787、2/2 兜底 404、`portal/nginx.conf` sha256 仍为 `58c70b8d…6e6c19`。**文档里写的 = 被测的。**

### 4.5 13 条白名单端点的语义标注（**其中 2 条存疑，执行前必须探**）

| 端点 | 类型 | 业务语义 | 仓库内引用 |
|---|---|---|---|
| `purify/overview` | 读 | 净化总览 | 仅契约 |
| `pulse/state` | 读 | 脉搏/心跳状态 | 仅契约 |
| **`pulse/act`** | **写（POST）** | **存疑** | **仅契约** |
| `alerts/queue` | 读 | 告警队列 | 仅契约 |
| **`alerts/act`** | **写（POST）** | **存疑** | **仅契约** |
| `observe/state` | 读 | 观测状态 | 仅契约 |
| `execution/health` | 读 | 执行健康 | 仅契约 |
| `tickets/open` | 读 | 未结工单 | 仅契约 |
| `evolution/summary` | 读 | 演化摘要 | 仅契约 |
| `gate/checkpoint` | 读 | 闸门检查点 | 仅契约 |
| `brief/latest` | 读 | 最新简报 | 仅契约 |
| `brief/list` | 读 | 简报列表 | 仅契约 |
| `event/agent_shadow_daily` | 读 | 日度事件流 | 仅契约 |

"仓库内引用"均为"仅契约"是**已实测**结论（全仓 `console-api` 命中 3 处：本审批文档、`portal/test_console_contract.py`、`tmp/team_coord_2026-10-19/T-P2_portal_exec.md`），不是估算。原因是 `console.html` 由 8787 自身 serve，**不在本仓**（宿主机 `portal/static/` 无此文件）——所以"仓库里没人引用"不等于"线上没人调"。

**执行前置探测（周一 21:00 前，只读 GET，不做写操作）：**

```
for p in purify/overview pulse/state alerts/queue alerts/act observe/state \
         execution/health tickets/open evolution/summary gate/checkpoint \
         brief/latest brief/list event/agent_shadow_daily; do
  printf '%-34s %s\n' "$p" "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1/console-api/api/$p)"
done
```
（`pulse/act`、`alerts/act` 只探 `--head` 或直接跳过写操作，**绝不 GET 一个 act 端点**。）

| 探测结果 | 判定 | 处置 |
|---|---|---|
| 200 | 端点真实存在 | 白名单原样保留 |
| 401 / 403 | 存在且需鉴权 | 原样保留（鉴权由 Hermes 负责，符合裁定 A） |
| **404** | **契约里的"幽灵端点"** | **不删**——先记录进本文档附录；删除契约白名单 = 改验收口径，需你另批（同 D10 性质） |
| 502 | 8787 未起或不认该前缀 | **D9 暂缓**，先查 8787 服务状态 |

> 404 也不删的理由：删了等于承认"契约写错了"，但更可能是"端点存在、前缀不同"。一周内不动契约，只记录。

### 4.6 鉴权口径对照表（**这张表本身就是一条 P1 发现**）

| 段 | 行号 | kind | `auth_request` | `X-Portal-Token` | `X-Portal-User` | 上游 |
|---|---|---|---|---|---|---|
| `= /console` | 1324 | `=` 精确 | 无 | **未声明 → 客户端自带者原样透传** | 未设 | 8787 |
| `~ ^/console-api(…)` | 本单新增 | `~` 正则 | 无（裁定 A） | **`""` 显式清空** | `laotian` 硬编码 | 8787 |
| `/console-api/` 兜底 | 本单新增 | 普通前缀 | 不涉及 | 不涉及（`return 404`） | 不涉及 | — |
| `^~ /hermes/` | 1301 | `^~` 前缀 | **有** `/_auth_guard` | **未声明 → 原样透传** | `laotian` 硬编码 | 8787 |
| `^~ /legion-api/` | 1011 | `^~` 前缀 | **有** | `$http_x_portal_token` **显式透传** | 未设 | 8096 |
| `^~ /api/case/` | 300 | `^~` 前缀 | **有** + 2 条 `auth_request_set` | 未声明 | 未设 | 8796 |

**对照读出的两件事：**

1. **`console-api` 的"清空 token"在现有 6 个段里是孤例。** 其余各段要么显式透传（`/legion-api/`），要么根本没声明——nginx 默认会把客户端自带的同名头原样转发。
2. **因此存在一个未闭合的问题（列 R6，本单不处理）：** 若 Hermes 侧把 `X-Portal-Token` 当作可信凭据，那么经 `/hermes/` 与 `/console` 进来的请求就带着**客户端自己填的** token。这不能靠本单解决，也不能靠"再加一道 `auth_request`"解决——需要先确认 8787 是否消费该头。**未实测，不写成结论。**

> 附：`auth_request_set` 全仓只有 2 处，都在 `location ^~ /api/case/`（302-303 行），**且同块 301 行就有 `auth_request`**——不存在"有 set 无 request"的块。此前"`/api/jev/` 有 `auth_request_set` 但没 `auth_request`"的说法经查**不成立**。


---

## 5. 验收（三层，缺一层不算过）

### 5.1 静态（改完立刻跑，不碰容器）

```
"C:\Program Files\Python311\python" -m pytest portal/test_console_contract.py -q
```
**期望：`2 passed, 5 skipped`。** 若出现 `failed`，直接回滚，不进第 5.2 层。
5 例 skip 是设计而非缺陷——它们要 `HERMES_CONSOLE_SOURCE` 指向源码 fixture 才评估浏览器侧逻辑。
（该期望已在 §4.4 用临时副本实测：两条主案 PASS、反例 S0/S1 均 FAIL，说明这个"通过"不是空转。）

### 5.2 容器语法（不 reload）

```
docker cp portal/nginx.conf ai-portal:/etc/nginx/conf.d/default.conf
docker exec ai-portal nginx -t
```
**期望：`syntax is ok` / `test is successful`，rc=0。** 失败 → 立即按 §6 回滚（此时尚未 reload，线上无感）。

### 5.3 冒烟（reload 后）

```
docker exec ai-portal nginx -s reload
curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/console-api/api/unknown      # 期望 404
curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/console-api/api/flow/rerun   # 期望 404
curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/console-api/api/pulse/state  # 期望 非 404（200/401 均可，由 Hermes 决定）
curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/console                        # 期望 200（回归）
curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/api/execution/health           # 期望 与改动前逐字相同
```
> 第 5 条必须**改前先录一次**再比对，不能凭记忆判断"应该 200"。

### 5.4 容器内一致性

```
docker exec ai-portal sha256sum /etc/nginx/conf.d/default.conf
```
**期望：等于宿主机 `portal/nginx.conf` 的 sha256。**

---

## 6. 回滚

**触发条件（任一即回滚，不讨论）：** `nginx -t` 非 0 / 冒烟出现 502 或 5xx / 白名单外路径非 404 / `/api/*` 行为与改前不一致。

**步骤：**
1. 备份已在 §5.2 之前生成：`portal/nginx.conf.bak-2026111X` + 记录 sha256 `58c70b8d…6e6c19`（§3 基线）。
2. `docker cp portal/nginx.conf.bak-<日期> ai-portal:/etc/nginx/conf.d/default.conf`
3. `docker exec ai-portal nginx -t` → `docker exec ai-portal nginx -s reload`
4. `docker exec ai-portal sha256sum` 复核 == `58c70b8d…6e6c19`
5. 重录冒烟五条，确认回到改动前基线。

**不可逆点：无。** 全程只 `docker cp` + `nginx -t` + `nginx -s reload`，**不重启容器、不重启 8091/8787/8789**（沿用 `deliverables/d1_q2/20261107/P0-03_drill_20261107_1900/run_drill.py` 已验证的序列）。
**最坏情形：** reload 后 502 —— 旧 worker 仍在跑，再 `cp` 回备份 + reload 即恢复，实测窗口 < 5s。

---

## 7. 风险与未知（**含 3 项未实测，不许当已知**）

| # | 项 | 级别 | 说明 |
|---|---|---|---|
| R1 | **8787 是否真提供这 13 条端点** | **未实测** | 冻结期不探测服务。若端点不存在，改完是 404（非 502），契约测试仍绿——**测试绿 ≠ 功能通**，必须靠 §5.3 第 3 条兜住 |
| R2 | **`/static/console.html` 是否在 Hermes 侧存在** | **未实测** | 宿主机 `portal/static/` 无此文件，注释称由 8787 serve，但未见实测记录 |
| R3 | **本块无 `auth_request`，靠 Hermes 自身会话 + CSRF** | **P1，需你裁定** | 契约明确不要求 `auth_request`，与 `/hermes/`、`/legion-api/` 口径不同。且 `X-Portal-User "laotian"` 为硬编码身份 → 经此路由的请求在 Hermes 视角**恒为 laotian**。这是既有模式（`/hermes/` 第 1309 行同款），但**把匿名入口和固定身份绑在一起**，等于把鉴权责任整体移交给 Hermes。**这不是我能替你决定的** |
| R4 | 顺序陷阱 | P2 | **已实测**（§4.4 的 S1）：同一白名单写成 `^~` 后从 13/13 掉到 0/13，且是**静默**的——日志无错、只表现为全 404。契约测试是这条唯一护栏 |
| R5 | 8787 未起时 502 | P3 | 与既有 `/console`、`/hermes/` 同款行为，不新增风险面 |

---

## 8. 执行前置与时间窗

- [ ] 周一 09:36 观察窗四份日志全 PASS（快照 / open / verify_open / paper_trade）
- [ ] 18:26 `_close.log` 判据⑤/F2 已评估
- [ ] **核对快照 `account_rules_version` 与 `paper_trade.py:700` 的清空逻辑是否按预期运作**
- [ ] **判据③ 差集为空** —— 差集非空（发生静默删除）则 **D9 暂缓**，先查模拟盘，不叠加第二个变更
- [ ] §4.5 端点探测已跑完，无 502（有 404 只记录，不阻断）
- [ ] 不与 `PaperTrade` 09:35 open、18:25 review/equity 时间窗重叠
- [ ] 窗口：**周一 21:00 后**（已裁定）
- [ ] 执行人：主理人；见证：老田（或授权后独立执行并回传 §5 全部输出）

---

## 9. 裁定记录与执行回执

### 9.1 已裁定（2026-11-14，不再讨论）

| 项 | 裁定 | 生效条件 |
|---|---|---|
| 是否执行 | **批** | §8 全部勾选 |
| 鉴权口径（R3） | **A**：沿用契约现状，不加 `auth_request`，`X-Portal-Token ""`，`X-Portal-User "laotian"` | 契约测试零改动 |
| 执行窗口 | **周一 21:00 后** | 判据③ 差集为空 |
| 回滚授权 | **自动**：`nginx -t` 非 0 / 冒烟 502 / 白名单外非 404 / `/api/execution/health` 行为变化 → 立即 `cp` 回备份 + reload，事后报 | 不需要中途请示 |

### 9.2 仍未确定（唯一一项）

| # | 事项 | 说明 |
|---|---|---|
| 1 | **若 §4.5 探测出 404 幽灵端点，是否清理契约白名单** | 清理 = 改验收口径（同 D10 性质），需你另批。我的默认动作是**只记录不删**，把它列进附录等下一个研发窗口 |

### 9.3 执行后回执格式（执行人填，附在本文档末尾）

```
D9 执行回执 <YYYY-MM-DD HH:MM>
前置：判据③ 差集 = 空 / 快照 account_rules_version = <值>
静态：pytest rc=<n> passed=<n> skipped=<n> failed=<n>
容器：nginx -t rc=<n>；container sha256=<...> == host sha256
冒烟：unknown=404 flow/rerun=404 pulse/state=<码> console=<码> api/execution/health=<码>（改前=<码>）
探测：13 端点 HTTP 码分布 = <200:n / 401:n / 404:n / 502:n>
回滚：未触发 / 已触发（原因：<...>，耗时 <n>s，复核 sha256=<...>）
残留：<无 / 具体项>
```

---

## 10. 附录：nginx 治理债实测基数（D9 之外，仅存档，不在本单范围）

立项前先把基数测准，否则工时估算会失真。以下均为 2026-11-14 15:10 对 `portal/nginx.conf`（1,389 行）的实测。

| 债 | 实测值 | 与既有诊断的差异 |
|---|---|---|
| G1 `proxy_pass` 复制粘贴 | `proxy_pass` **指令 89 条**（`grep -c proxy_pass` 得 96，其中 6 行是注释、1 行是 `proxy_pass_request_body`——**计数含关键词 ≠ 计数指令**）；`set $h host.docker.internal` **87 处**；指向 8091 的 **61 条**；上游去重 **16 个** | 诊断称"40+ 次" → 实测 89/87。此前我写"96 处"也偏高（把注释算进去了），已更正 |
| G2 无 `upstream` 块 | `upstream` 块 **0** 个 ✅ 准确 | 但 41 行有 `resolver 192.168.65.7 valid=30s ipv6=off;` → **"DNS 解析无缓存"不成立**，有 30s 缓存。真实代价是"每请求走 resolver"而非"每请求无缓存" |
| G3 `auth_request` 口径散 | `auth_request` **58** 处；`auth_request_set` **2** 处（均在 `/api/case/`，同块 301 行有 `auth_request`） | **"`/api/jev/` 有 set 无 request"不成立**。真实问题是 6 个相关段对 `X-Portal-Token` 三种口径并存（显式清空 / 显式透传 / 未声明即默认透传），见 §4.6 |

**上游分布（去重 16 个，供 upstream 立项直接取用）：**

| 上游 | 条数 | 上游 | 条数 |
|---|---|---|---|
| `$h:8091` | 61 | `$h:8100` | 1 |
| `$h:8796` | 5 | `$h:8096` | 1 |
| `$h:8791` | 4 | `$h:8094` | 1 |
| `$h:8787` | 4 | `$h:4100` | 1 |
| `$h:8789` | 3 | `$h:3000` | 1 |
| `$h:8097` | 2 | `$h:11434` | 1 |
| `$h:8888` | 1 | `$h:8103` | 1 |
| `$h:8105` | 1 | `host.docker.internal:8105`（硬编码，无 `set $h`） | 1 |

**因此收益的正确表述是"单点化"，不是"96→7"：** 16 个上游 → 16 个 `upstream` 块；每条 location 从 2 行（`set $h` + `proxy_pass`）降到 1 行（`proxy_pass http://<name>;`），净省约 87 行；**真正的价值是"改 8091 一处影响 61 条"**，而端口定义从 16 处散落收敛为 16 个具名块。数字不是"7 处"，更不是"1 处"。

**两条给立项的硬提醒：**

1. **`upstream` 块不是"机械替换"。** 现有 87 处走的是"变量 `proxy_pass` + `resolver`"运行时解析路径，改成 `upstream` 是静态解析 + 被动健康检查，属**反代架构变更**。除逐段替换外，还要处理 `host.docker.internal` 解析语义、`/probe/*` 探测、`/quant-api/` 等无 `set $h` 的段。必须单独立项 + 全量冒烟 + 单独窗口。
2. **"用 PR + 门禁"当前不可执行**：本仓未推送提交 **17 个**（截至 2026-11-14 15:40，且仍在增长——本核对期间 14:51→14:53→14:58 连续新增 3 个），并行工位共用同一 `.git`，无分支隔离。PR 流程的前提是先做 worktree/分支隔离——那本身是另一项改造，别把它当作 D9 的后续步骤顺带完成。

### 10.1 立项前必须先确认的三件事（诸葛亮 2026-11-14 定，归档备查）

| 债 | 立项前必须确认 | 未确认就动的后果 |
|---|---|---|
| G1+G2 `upstream` 块 | ① 现有 87 处走的是"变量 `proxy_pass` + `resolver`"**运行时解析**路径，改 `upstream` 是**反代架构变更**，不是机械替换；② `host.docker.internal` 在 `upstream` 块里的解析语义可能与 `resolver` 路径不同，**必须先单点试测一次再全量替换** | 一次性全量替换后若解析语义变了，是**全站 502**，且回滚面覆盖 87 处而非 16 行 |
| G3 鉴权口径 | **先确认 8787 是否消费 `X-Portal-Token`**：<br>· **不消费** → R6（客户端自带 token 默认透传）**实际不构成问题**，只需在口径矩阵里标注一致性；<br>· **消费** → 先与 Hermes 侧对齐口径，**再**改 nginx | 反过来做（先改 nginx）等于在没搞清信任边界前重排鉴权，可能造成越权或全量 401 |
| 并行工位 | 未推送提交已 17 个、无 worktree 隔离 → **PR + 门禁流程当前不可执行**，立项的"门禁"前置是 worktree/分支改造 | 把 worktree 改造当成 D9 的"顺带一步"，一定做不完也做不对——它自己就是一个独立立项 |

> 基数说明：§10 的 **89 条指令 / 87 处 `set $h` / 16 个上游**为全文件全量统计。此前"40+ 次"的估算源于只 grep 前 100 行（诸葛亮 2026-11-14 自行纠正）；而"96 处"是我的第二个错——`grep -c proxy_pass` 把 6 行注释和 `proxy_pass_request_body` 一并计入。**同一个坑踩了两次：计数口径必须写明"数的是什么"。**

---

*本文档只陈述证据与方案，不含任何已执行的改动。冻结期内不落盘、不 reload、不探测 8787。*
