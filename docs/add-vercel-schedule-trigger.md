# 用 Vercel Schedules 准时触发 daily / distribution（M22）

> 一句话：GitHub Actions 的 `schedule` 现在会迟到 5–10 小时，收盘后的临时结果因此整晚出不来。
> 加一个**准时的外部触发**：Vercel Schedules 按美东时间调用站点上的 `/api/dispatch/<workflow>`，
> 这个 Route Handler 再调 GitHub 的 `workflow_dispatch`。**GitHub 原有的 cron 一条不删**，降级为兜底。
>
> 撰写日期：2026-12-11。状态：**已实现**（用户 2026-12-11：「就用 schedule」）；**上线需要 §6 的两步人工配置**
> （分支 `m22-vercel-schedules-trigger`）。闸门记录：[`reviews/M22.md`](./reviews/M22.md)。

## 1. 起因（2026-12-10 实测）

美东 12-10 20:45（UTC 12-11 01:45），页面还停在「数据截至 2026-12-09」：

- 晚间八条 cron（`0 21`…`0 1` UTC，EST 16:00–20:00）**一条都还没触发**。不是失败，是没开始。
- 当天最后一跑出现在 19:57Z（美东 14:57），只能是早上的定稿 cron（`0 13` / `0 15`）迟到了 5–7 小时；
  它按规则记 `skipped_too_early`。
- 12-09 的晚间第一跑迟到约 5 小时；12-10 早上 09:08Z / 10:01Z / 10:58Z 那几跑看时间像是前一晚的晚间 cron 迟到 8–10 小时。
- 01:53Z 手动 `workflow_dispatch` 一次：**几秒内开始**，`ok_preliminary`，12-10 的 17 只写成临时值。

所以 `daily.yml` 头部那张「准时 / 迟到 3h」的落点表已经不是生产里的表。
[`provisional-close.md`](./provisional-close.md) 的两段式逻辑本身没错 —— 它的前提「17:00 ET 之后会有一跑」不成立。
GitHub 文档本来就写着高负载时 schedule 可能延迟甚至丢弃，这不是能修的东西，只能换一个准时的触发源。

## 2. 为什么是 Vercel Schedules

| 选项 | 结论 |
|---|---|
| 继续加 GitHub cron | 不解决问题：迟到的是整个 schedule 机制，加多少条都一样迟 |
| 旧版 Vercel Cron Jobs（`crons`） | Hobby 每条每天一次、**整点内任意时刻**触发（最多差 59 分钟）、只认 UTC；文档已标为将迁移到 Schedules |
| **Vercel Schedules（`schedules`，Beta）** | **采用**。所有套餐可用；每条可设 **IANA 时区**（夏令时由 Vercel 处理，不必像 `daily.yml` 那样写两套 UTC）；Hobby 固定 15 分钟 jitter，即在预定时刻**之后** 0–15 分钟内开始；Hobby 每计费周期 5,000 次运行 |
| cron-job.org 等第三方 | 多一个账号、多一份凭证放在第三方；站点本来就在 Vercel 上，不必 |

事实来源：Vercel 文档 `docs/schedules`、`schedules/configuration`、`schedules/concepts`、`schedules/limits`、
`schedules/migrate-from-cron-jobs`（2026-12-11 读取）。**Beta 的限额可能在 GA 前变动**，所以 §6 要求上线后实测一次落点。

## 3. 设计

### 3.1 链路

```
Vercel Schedules（America/New_York）
  └─ POST /api/dispatch/<daily|distribution>
       Authorization: Bearer <CRON_SECRET>          ← Vercel 自动带上
       └─ Route Handler：验 secret → 查白名单 → POST GitHub
            https://api.github.com/repos/<owner>/<repo>/actions/workflows/<file>/dispatches
            { "ref": "main" }                        ← 用 GITHUB_DISPATCH_TOKEN
              └─ 与 cron 触发的那一跑**完全相同**的 workflow 与代码路径
```

**管道一行不改。** 被触发的就是现有的 `daily.yml` / `distribution.yml`，`workflow_dispatch` 本来就在它们的 `on:` 里；
不传 `inputs`，于是 `force=false`、`date=""`，与 cron 那一跑等价。

### 3.2 为什么多触发是安全的

- 两个 workflow 都是 `concurrency` 排队、不取消**正在跑的**。但 GitHub 的并发组只留**一个**等待中的跑：
  再来一个，较早那个等待中的会被标成 `cancelled`。cron 迟到后与 Vercel 那一跑撞上时，run 列表里会出现这种
  `cancelled`，**它不是故障**：所有触发都不带 inputs、跑同一份 `main`，留下哪一个都一样。
- `run_daily` 拿到定稿之后，同一天的后续跑记 `skipped_already_done`（20 秒级空转），次日早上那一跑记 `skipped_too_early`（周末、假日为 `skipped_holiday`）；distribution 的 D 已算过且全部终态就退出。
- Vercel 文档说一次运行**可能重复投递**，同理无害。
- Vercel 对 path 目标**不重试**。一次 dispatch 失败的后果是「回到今天的状态」：下一个 Vercel 槽或迟到的 GitHub cron 补上。

### 3.3 时刻表（全部 `timezone: "America/New_York"`；正常落点 = 预定时刻 + 0–15 分钟的 jitter）

| 名字 | cron（ET） | 正常落点 | 目的 | 依据 |
|---|---|---|---|---|
| `daily-provisional` | `5 17 * * 1-5` | 17:05–17:20 | 收盘 +1h 出临时值 | 全日市闸门 2 在 16:00 + `settle_minutes`(60) = 17:00 放行 |
| `daily-final` | `45 21 * * 1-5` | 21:45–22:00 | 当晚定稿 | 21:30 = 收盘 + `final_settle_minutes`(330) |
| `daily-late` | `45 22 * * 1-5` | 22:45–23:00 | 供应商当晚没出数时，走到告警那一侧 | 必须晚于 `vendor_deadline_et`(22:30) 且早于 ET 午夜 |
| `daily-morning` | `5 9 * * *` | 09:05–09:20 | 定稿上一个 session（含周末、假日） | 与 `daily.yml` 早上两条同一职责 |
| `distribution-evening` | `35 22 * * 1-5` | 22:35–22:50 | 当晚算分布 | `run_distribution` 在 **D 当日 `vendor_deadline_et`（22:30）之前不算 D**（`run_distribution.py` 的供应商结算条件，[`add-return-distribution.md`](./add-return-distribution.md) §2.4 规则 1）；也晚于 `daily-final` 最晚落点 22:00 + 一跑（实测最长约 2 分钟） |
| `distribution-late` | `15 23 * * 1-5` | 23:15–23:30 | 补 `daily-late` 才定稿的那天 | 晚于 `daily-late` 最晚落点 23:00 + 一跑 |
| `distribution-morning` | `35 9 * * *` | 09:35–09:50 | 补早上才定稿的那天；D+1 日 09:00 之后的复核 | 晚于 `daily-morning` 最晚落点 09:20 + 一跑，且晚于 `RECHECK_AT`（09:00） |

- daily 一跑实测最长约 2 分钟，按设计最长 5–10 分钟（`run_daily.py` 的抓取注释）。`distribution-late` / `distribution-morning`
  与它们所跟的 daily 槽之间是 15 分钟，扣掉 10 分钟一跑还剩 5 分钟；跑超了只是那一槽空转、下一槽或 GitHub cron 补上，不会错数。
- 半日市（13:00 收盘）：闸门 14:00 放行、18:30 定稿。17:05 那一跑出临时值，21:45 那一跑定稿 —— 都覆盖到。
- 假日、周末的晚间槽不存在（`1-5`）；假日当天的晚间槽照样触发，由闸门判 `skipped_*`，无害。
- 用量：工作日 7 次、周末 2 次，约 170 次/月，远低于 Hobby 的 5,000。
- **「正常落点」不是硬保证。** Vercel 文档（`schedules/concepts` 的 late and missed runs）：平台没能按时投递时，一次运行会**迟到补投**，
  直到过期（jitter 窗口 + 两次运行的最短间隔）才跳过 —— 对每天一次的槽，这意味着最多可能晚将近一天。
  **这不影响正确性，只影响准时**：管道的每个决定都按**它实际开始那一刻的墙上时间**重新判（闸门 2、定稿时刻、`vendor_grace`、
  分布的 22:30 截止与 09:00 复核、终态幂等），从不读「这是哪一槽」。迟到的一跑落在哪个时刻，就等价于那个时刻的一次手动 dispatch：
  要么做那个时刻该做的事，要么 `skipped_*` 空转。17:05 那一槽迟到过了 ET 午夜，上一个 session 还没全员定稿就是一次定稿跑，否则 `skipped_*`；分布槽迟到到次日上午，算的就是那时规则 1 选出的 D。
  所以本表与 §5 的排期测试保证的是「**按时投递时**每一槽都有用」，不保证每一槽都按时；按时性的退路仍是下一槽与 GitHub cron。
- **这张表由测试绑住**（§5），不靠读者心算：改 `settle_minutes`、`final_settle_minutes`、`vendor_deadline_et`
  或 `vercel.json` 任何一边，落点不再成立时测试变红。

### 3.4 Route Handler：`web/app/api/dispatch/[workflow]/route.ts`

逻辑全在 `web/lib/dispatch.ts`（纯函数，`fetch` 由参数注入，可测）；route 只负责把 `Request` 与环境变量交给它。

| 情形 | 返回 | 说明 |
|---|---|---|
| 没配 `CRON_SECRET`，或短于 16 个字符 | 503 `not_configured` | **fail closed**：没有 secret 就没有任何人能触发；Vercel 自己要求 ≥16 字符，更短的值视同没配 |
| `Authorization` 不是 `Bearer <CRON_SECRET>` | 401 | 恒定时间比较（同 `middleware.ts` 的理由） |
| `<workflow>` 不在白名单 | 404 | 白名单写死 `{ daily: "daily.yml", distribution: "distribution.yml" }`，**不接受任意文件名** |
| 没配 `GITHUB_DISPATCH_TOKEN` | 503 `not_configured` | 鉴权之后才判，不对外暴露配置状态 |
| GitHub 返回 2xx | 200 `{ ok: true, workflow }` | 文档返回 204（新版可带 run 详情时为 200），统一按 2xx |
| GitHub 非 2xx / 超时（10 秒）/ 网络错误 | 502 `{ ok: false, status }` | `console.error` 一行进 Vercel 日志；**不回显 GitHub 的响应体与任何 header** |

- 只接受 `POST`（Schedules 的默认方法）；其他方法 Next 自动 405。
- `owner/repo` 从 `config/app.yaml` 的 `site.repo_url` 解析 —— 仓库地址只有一份。解析不出就 503，不猜。
  读它走 `web/lib/config.ts`，与首页同一条路径（首页的 ISR 重生成在运行时同样读 `../config`）；
  万一函数包里缺了 YAML，模块加载即抛错，得到的是 500 而不是 503 —— 同样是 fail closed，§6 第 4 步的验收会看到。
- `ref` 写死 `main`：只有合进 `main` 的代码才配拿写库凭证（`create-project.md` §8.3 的同一条原则）。
- 路径在 `/api/*` 下，`middleware.ts` 的 matcher 已经排除它（否则会被 307 到 `/login`，而 Vercel 不跟随跳转 —— 静默失败）。

### 3.5 凭证

| 名字 | 放在哪 | 是什么 | 权限 |
|---|---|---|---|
| `CRON_SECRET` | Vercel env（Production） | ≥16 字符随机串；Vercel 自动放进 `Authorization` | 只用来证明「这是我的 schedule」 |
| `GITHUB_DISPATCH_TOKEN` | Vercel env（Production） | **fine-grained PAT**，只授权 `sudoghut/markme` 一个仓库 | **Actions: Read and write**（`workflow_dispatch` 所需）；其余全无。读不到代码、改不了仓库、拿不到 Actions secrets |

- **泄露面（如实写，别往小里说）。** `ref: main` 与「不传 inputs」是 **route 的**约束，不是 **token 的**。
  `Actions: Read and write` 是 `workflow_dispatch` 的最低权限，但同一权限还能：
  - 在仓库里**任何分支或 tag** 上触发，并带任意 inputs（daily 的 `force`、distribution 的 `date`）——
    那一跑照样拿到仓库级的 `MARKME_DB_URL`；
  - **重跑** 30 天内的任何 run（用当时的提交、现在的 secret）；
  - **禁用仓库里任何 workflow** —— `daily.yml` / `distribution.yml`（连 §4 依赖的 GitHub cron 兜底一起停掉），也包括 keepalive / heartbeat（不变式、健康检查、备份静默停摆）；
  - 在旧 ref 上 dispatch `macro.yml`、`backfill.yml`；
  - 取消 run、删除 run / 日志 / artifact / cache；批准待审的 fork PR workflow run。

  它**不能**读 secret、不能写仓库内容。分支只有仓库所有者能推，fork PR 的 ref 不是分支、不能被 dispatch，
  所以「任意分支」的实际范围是所有者自己推过的分支。
  这些操作都要先拿到 Vercel 的 Production env；**疑似泄露时的处置写在 `create-project.md` §8.5**。
  更彻底的加固 —— 把 `MARKME_DB_URL` 移进只允许 `main` 部署的 GitHub Environment，让「只有 `main` 拿写库凭证」
  成为服务端保证 —— 会改动现有两个 workflow 与 secret 的存放位置，记进 `BACKLOG.md`，不在本里程碑做。
- `CRON_SECRET` 单独泄露的后果小得多：只能触发白名单里两个 workflow、`main`、不带 inputs，见 §3.2。
- **Vercel 在构建期读取 `CRON_SECRET`**：改它要重新部署才生效（文档原话）。
- PAT 有有效期。过期后每次 dispatch 都 502，**系统退回今天的状态**（只剩迟到的 GitHub cron），不会错数。
  到期日记进 `docs/reviews/M22.md` 的上线一节；到期前的提醒与「触发链路断了」的监控记进 `BACKLOG.md`。

## 4. 明确不做

- **不删 GitHub cron。** 它是兜底：Vercel 那一侧出任何问题（Beta 变动、PAT 过期、部署失败），行为退回今天。
- 不改管道代码、不改 `private.runs` 语义、不改闸门。
- 不触发 `macro`：它两跑都是「取最新」、对时刻不敏感（`macro.yml` 头部），迟到无害。
- 不做「dispatch 失败就告警」的新通道。dead-man's switch（`HEALTHCHECK_URL`）与 `/api/health` 的陈旧判据已经覆盖「数据没更新」这一结果；
  另加一条只看触发链路的监控记进 `BACKLOG.md`。

## 5. 实现清单（todo）

每一项完成后过两道闸门（`AGENTS.md`），干净了才做下一项。

- [x] **1. 本计划**：`docs/add-vercel-schedule-trigger.md`、根 `README.md` 计划清单登记、`docs/reviews/M22.md`。
- [ ] **2. 实现**
  - [x] `web/lib/dispatch.ts`：鉴权、白名单、解析 `repo_url`、调 GitHub、把结果映射成 §3.4 的状态码。
  - [x] `web/app/api/dispatch/[workflow]/route.ts`：薄壳，`POST` only，`dynamic = "force-dynamic"`。
  - [x] `web/vercel.json`：§3.3 的七条 `schedules`（Root Directory 是 `web/`，所以文件放这里）。
  - [x] `web/lib/dispatch.test.ts`（`npm test`）：§3.4 表里每一行；发给 GitHub 的 URL / method / headers / body；
        `vercel.json` 的每条 path 都落在白名单里、白名单里的每个文件都存在且声明了 `workflow_dispatch`。
  - [x] `pipeline/tests/test_vercel_schedules.py`：读 `web/vercel.json` 与 `config/app.yaml`，
        对 EDT / EST 各一个交易日、全日市与半日市，**按 1 分钟粒度扫 0–15 分钟 jitter**，用 `calendar_gate.when_to_run` 断言：
        `daily-provisional` 每个落点都放行；有一槽每个落点都 ≥ 定稿时刻；有一槽每个落点都 ≥ `vendor_deadline_et` 且 < ET 午夜；
        每条 distribution 槽的最早落点晚于它所跟的 daily 槽的最晚落点 + 5 分钟；**晚间的 distribution 槽每个落点都 ≥ `vendor_deadline_et`
        且 < ET 午夜**（否则 `run_distribution` 判「供应商结算时刻还没到」空转）；早上的 distribution 槽 ≥ `RECHECK_AT`；
        所有条目 `timezone == "America/New_York"`。
  - [x] `daily.yml`、`distribution.yml` 头部各加一段：准时触发来自 Vercel（指向本文），cron 降级为兜底，所以不删。
  - [x] 变异测试：逐条还原鉴权、白名单、时刻表，确认被对应测试抓到。
- [ ] **3. 合并**：开 PR、rebase merge、删分支。

## 6. 上线（合并之后，需要用户在 GitHub / Vercel 控制台各做一步）

部署顺序**不是硬性的**：代码先上线而 env 没配时，schedule 每次拿到 503，什么都不发生，与今天相同。

1. GitHub → Settings → Developer settings → Fine-grained tokens：新建，Repository access 只选 `sudoghut/markme`，
   Permissions → Repository → **Actions: Read and write**。记下到期日。
2. Vercel → 项目 → Settings → Environment Variables：`GITHUB_DISPATCH_TOKEN` = 上一步的 token；
   `CRON_SECRET` = 一段随机串（例如 `openssl rand -hex 32`）。**两条都只勾 Production**（控制台默认三个环境全勾，
   要手动去掉 Preview 与 Development —— Preview 部署可能跑 fork PR 的代码），并标 **Sensitive**。
3. 重新部署一次 Production（`CRON_SECRET` 构建期读取）。确认 Vercel 项目页的 Schedules 列出 7 条、状态 Active。
   若 production 开了 Vercel Deployment Protection：文档没说 Schedules 的请求是否绕过它。
   不绕过的话每一槽都会被拦在 route 之前、静默落空（GitHub cron 兜底照旧）—— 第 4 步的验收正好能看出来。
4. **验收**（上线后第一个交易日）：`gh run list --workflow daily.yml --event workflow_dispatch`（时间是 UTC）里，
   17:05–17:20 ET 与 21:45–22:00 ET 两个窗口各**开始**一跑 —— 验的是触发链路，**不论那一跑的状态**：
   迟到的 GitHub cron 可能先定稿或占了队列（于是记 `skipped_already_done` / `cancelled`），供应商慢时记 `stale_vendor`，都不是触发的问题。
   正常情况下第一跑的日志（或 `private.runs`）是 `ok_preliminary`，第二跑是 `ok`。
   某个窗口里没有出现 run 时，先看 Vercel 项目的 Schedules 运行历史：那一槽若是**迟到补投**（§3.3）或根本没投递，是 Vercel 侧的按时性问题，
   不是触发链路坏了；若投递了而返回非 2xx，按 §3.4 的状态码排查：
   - 401：route 自己回的是 JSON `{"ok":false}` → `CRON_SECRET` 不对，或设了之后**没重新部署**（它在构建期读取）；
     回的是 Vercel 的认证页而不是 JSON → 被 Deployment Protection 拦在 route 之前（第 3 步那段）。
   - 503：两条 env 之一没配（或 `CRON_SECRET` 短于 16 字符）；两条都配了仍是 503 → `config/app.yaml` 的 `site.repo_url` 解析不出。
   - 500：函数包里缺了 `config/*.yaml`，模块加载即失败（§3.4）。
   - 502：GitHub 那一侧的错，看 Vercel 日志里 `[dispatch]` 那行的状态码（401 = PAT 失效或过期，403 = 权限不够，404 = 仓库或文件不对，422 = ref 不对）。实测的落点与 Vercel Schedules 页面的运行历史一起记进 `reviews/M22.md`。

回滚：删掉 `web/vercel.json` 里的 `schedules`（或在 Vercel 控制台把它们设为 Inactive），GitHub cron 原样在跑。
