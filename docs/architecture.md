# 签到会开源版 · 技术架构

签到会开源版是一个单机构、单进程的报名与签到/核销系统：FastAPI 后端 + 原生 HTML/CSS/JS 前端，数据落在部署方自己的 SQLite 或 PostgreSQL 里，没有 Redis、消息队列或多租户层。

本文描述 v0.1.0 的实际实现，每条都指向仓库内的代码。与 README 冲突时以代码为准。

---

## 技术栈

| 层 | 选型 | 代码位置 |
|---|---|---|
| 后端 | FastAPI + Uvicorn，单进程 | `backend/main.py`：`FastAPI(title="signin", version="0.1.0")` |
| 数据库 | SQLite（默认）/ PostgreSQL，方言适配层 | `backend/pgcompat.py`、`backend/db.py` |
| 前端 | 原生 HTML / CSS / JS，无 npm、无构建框架 | `frontend/` |
| 前端产物 | Python 脚本拼接骨架与片段 | `scripts/build.py` |

前端不用框架是刻意的：改一句提示语不需要装 node_modules，也不需要等打包。

## 服务装配

`backend/main.py` 挂四层中间件（从内到外）：活动上下文 → 限流 → 日志 → CORS。
顺序不能反：Starlette 的 `add_middleware` 插到列表头部，反了会导致 429 响应缺 CORS 头、
被限流拒绝的请求不进日志。

注册的路由模块共 8 个：

| 模块 | 职责 |
|---|---|
| `public` | 参与者接口：报名、签到、状态查询、现场补录 |
| `staff` | 工作人员接口：核销查询/确认、离线令牌与同步 |
| `admin` | 主办方接口：名单、日志、时段、表单配置 |
| `cta` | 渠道按钮配置 |
| `p8` | 批量核销与现场最小导出 |
| `agenda` | 议程与嘉宾 |
| `attachment` | 附件上传 |
| `material` | 物料（日历、海报、指引） |

## 数据模型

`backend/db.py` 的 `SCHEMA` 定义 30 张表，覆盖活动、报名、签到、工作人员、物料、议程、附件、风控词与管理日志。
（2026-11-30 从 36 张删掉 6 张得来。提交信息里写过「40→34」，那是用 `grep -c` 把注释和
迁移里的重复建表语句一起数进去的误计数；精确口径是 SCHEMA 36→30。）
数据库按 `activity_id` 区分活动；平台化前的单活动期主键 `id=1`，迁移时老数据全部归到默认活动 1。

启动时的两步迁移是必要的：

1. `CREATE TABLE IF NOT EXISTS` 只管新表，老库已有表不会被重建；
2. `_migrate()` 逐条判重后 `ALTER TABLE ADD COLUMN`，补上老库缺的列。

这两步让"新库建表"和"老库升级"走同一条路径，避免换环境时有人手工改库、有人靠代码补列，两边不一致。

**库名闸门**：库文件名（SQLite）或库名（PG）必须包含 `DB_ENV` 的值，否则拒绝启动。
这是防串库的 fail-fast：把测试库连到生产配置会立刻失败，而不是静默写错地方。

## 报名与凭证码

报名接口 `POST /api/register`（`backend/routers/public.py`）提交后生成一条 `registration` 记录，
其中 `credential_code` 是 8 位凭证码，由 `backend/db.py` 的 `gen_code()` 生成：

```python
return secrets.token_hex(4).upper()   # 8 位十六进制大写
```

同一 openid 再次提交按"修改信息"处理——保留原凭证码，只更新内容（`public.py` 约 346 行）。
凭证码与报名信息绑定，页面展示与二维码同源。

## 签到与核销

**写入签到记录的共用幂等实现**在 `backend/checkin_core.py` 的 `record()`。它有 5 个调用点：

| 调用点 | 接口 | method 标记 |
|---|---|---|
| 自助签到 | `POST /api/checkin` | 自助 |
| 工作人员核销确认 | `POST /api/verify/confirm` | 核销 |
| 离线同步 | `POST /api/verify/offline-sync` | `offline` |
| 后台手工登记 | `POST /api/admin/manual-checkin` | 手工 |
| 批量核销 | `POST /api/admin/activity/{aid}/batch-verify` | `batch` |

**现场补录 `POST /api/walkin` 不走 `checkin_core`**——它在 `public.py` 里直接写 `checkin` 表：
命中已有报名时先查 `checked_at`，有值就跳过插入；没有报名则新建报名再签到。
这是历史实现，不要把它算进幂等核心的三条入口里。

**幂等键是 `registration_id`**，不是凭证码本身。数据库唯一约束
`idx_checkin_dedup ON checkin(activity_id, registration_id) WHERE checked_at IS NOT NULL`
是正确性的兜底；写入时捕获唯一约束冲突（SQLite `IntegrityError` 与 PG `UniqueViolation` 都识别），
翻译成"已核销"返回，不抛 500。应用层仍保留一次 SELECT 做快速返回——
绝大多数重复请求走这条路，但真正的正确性靠数据库约束，因为并发窗口里
两次 INSERT 可能同时通过应用层检查。

重复扫码的表现：HTTP 200，`{"ok": true, "status": "already", "checked_at": <时间>}`，
不产生第二条签到记录。

## 时段闸门

`backend/gate.py` 的 `gate_state()` 是签到开放与否的唯一判定入口。返回字段包括
`checkin_switch`（人工开关）、`in_window`（是否在时段内）、`checkin_open`（两者合取的生效值）、
`window_invalid`（库里时间串是否坏掉）、`server_time` 与 `window`。

签到开放 = 人工开关打开 **且** 当前时间落在窗口内。报名提交不受时段闸门限制。

**闸门实际检查点**：`gate_state()` 只在 `POST /api/checkin`（自助签到）与 `POST /api/walkin`（现场补录）
两个入口被调用。工作人员核销 `POST /api/verify/confirm`、批量核销、后台手工登记与离线同步
都不查时段——它们是现场人工操作的兜底通道，不受窗口拦截。
这与 CHANGELOG「核销受时段控制」的概括不完全一致，以本节代码事实为准。

**默认关闭**：`CHECKIN_SWITCH` 默认 `false`，避免活动没开始就有人签上。
时段留空时取"启动当天的 09:00–18:00"，所以在晚上做部署验收会看到"当前不在签到时段"——
这是默认值，不是故障。后台「时段设置」改一次即生效（以数据库为准），`.env` 只是首次启动的默认。

库里时间串坏掉时不让签到入口整体 500：退回环境变量窗口继续服务，同时把 `window_invalid` 报给后台。

## 认证

| 凭据 | 用途 | 规则 |
|---|---|---|
| `ADMIN_TOKEN` | 主办方后台密码 + 启动强口令；首次启动时创建 `admin` 账号 | 至少 12 位，弱口令拒绝启动 |
| `STAFF_TOKENS` | 现场工作人员的核销/补录口令，逗号分隔 | 每项至少 12 位 |

两者都可用 `ALLOW_WEAK_TOKEN=1` 临时放行（仅供调试，不要在生产使用）。
后台登录账号是 `admin`，密码就是 `.env` 里的 `ADMIN_TOKEN`。
改 `ADMIN_TOKEN` 只影响新库——已有数据库里存的仍是首次建库时的口令。

## 前端构建

`python3 scripts/build.py` 从骨架与片段拼出 2 个产物：

- `frontend/index.html` + `frontend/js/app.js`：参与者端 + 现场工作人员
- `frontend/admin/index.html` + `frontend/admin/admin.js`：运营控制台

产物已入库，clone 后不装 Python 也能直接跑；改了 `frontend/public/`、`admin/`、`flows/` 或 `core/` 下的源码，
必须重新构建并把产物一起提交。构建脚本 `--check` 只比对产物是否为最新，不写文件。

## 已知边界

- **单机构**：一个部署对应一个主办机构，不内置多租户与机构切换。
- **无短信**：不接短信通道；凭证靠页面展示、二维码与微信 openid 传递。
- **无在线支付**：不做售票与订单，报名不收费。
- **容量**：推荐 50–300 人单场。并发压测取自本地单 worker + SQLite，不含网关与公网链路，
  数字与边界见 `CHANGELOG.md`。
- **`0.x` 表结构可能变动**：跨版本升级前先备份 `./data`。

## 相关文档

- [README](../README.md)：安装、配置、FAQ
- [CHANGELOG](../CHANGELOG.md)：版本变更与已知边界
- [完整技术 FAQ](faq.md)：端口、反代、数据库切换、备份等
