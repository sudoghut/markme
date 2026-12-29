# BACKLOG

Review 闸门产出的 nice-to-have：**不阻塞当前里程碑，但也不该被忘掉**。
条目按「哪个里程碑会撞上它」归类，而不是按提出时间。

---

## M2（指标引擎）之前

- **`pytest-cov` 尚未接入。** M0 把它从依赖里去掉了 —— 声明了却没人用比没有更糟。
  M2 开始写真正的测试时再加回来，并同时配 `[tool.coverage]` 与 `addopts` 里的 `--cov`。

## M4（抓取与写入）之前 —— 优先级最高的一组

- **yfinance 1.7.0 的五项实测核对。** 设计文档（§3.0 / §3.5 / §7.3）是对着
  0.2.x 的 API 写的，而 `uv.lock` 解析到了 **1.7.0**。已实测确认三项：
  | 项 | 状态 |
  |---|---|
  | `auto_adjust` 默认值为 `True`（§3.0 规则 4 的警告成立） | ✅ 已确认 |
  | `auto_adjust=False` 时仍返回独立的 `Adj Close` 列 | ✅ 已确认 |
  | 分红股 `close != adj_close`（§3.0 规则 4 的 CI 不变式可满足） | ✅ AAPL 13/13 行 |
  | 原始 `Close` 已做拆股调整（NVDA 2024-06-10 的 10:1 无断崖） | ✅ 已确认 |
  | `Ticker.calendar` 的返回类型与 `Ex-Dividend Date` 键名，且它是**下一次**而非最近一次 | ⬜ 待测 |
  | `Ticker.earnings_dates` 仍是 property，且覆盖前后各约 4 季 | ⬜ 待测 |
  | `Ticker.dividends` 仍返回全历史，金额仍是拆股调整后 | ⬜ 待测 |
  | 多标的 `download()` 的 MultiIndex 形状；`threads=False` 满足 §7.3.1 的「串行不并发」；如何设诚实的 User-Agent（1.7.0 走 `curl_cffi` 而非 `requests`） | ⬜ 待测 |

- **`filterwarnings = ["error"]` 的定向放行。** pandas 3.x 与 yfinance 都话多。
  上游的 `DeprecationWarning` 会在 collection 阶段就让整套测试变红，
  而失败信息会指向我们的测试而不是那次依赖升级。
  → 届时**加定向条目**（如 `"default::DeprecationWarning:yfinance.*"`），
  **不要**把全局放松成非 error。

- **Stooq 降级路径的 HTTP 依赖。** `requests` 目前只是 yfinance 的传递依赖。
  若 `fetch.py` 直接 import 它，就要提升为直接依赖；
  或者用 `pandas.read_csv(url)`，那样不需要新增任何依赖。

## M3（数据库）之前 —— ~~已还~~

- ~~**删掉 `test_config.py` 里的 `REAL_METRICS_COLUMNS` 常量。**~~
  **M3 已还。** `pipeline/schema.py` 现在真的解析 `0001_init.sql`，那份手抄常量
  已删除。顺带：解析器本身改成词法感知的（`pipeline/sqltext.py`），
  因为一个**答错而不是报错**的解析器会让 §6.2 的双向校验永远通过。

## M6 / M7（前端）之前

- **`dim_when` 需要一个 TypeScript 孪生实现。** §6.1 说前端用 js-yaml 直接读 YAML，
  所以 `DimExpr.evaluate` 的语义要在前端重写一遍。**两份实现就是两个要对齐的地方**，
  所以务必对齐这几条而不只是比较运算：
  - Kleene 三值 `and` / `or`（`False and NULL` → False，`NULL and True` → NULL）
  - `null` / `NaN` / **`Infinity`** / 非数值 一律 → 打灰（fail closed）
  - 求值期绝不抛异常
  - 根节点必须是比较或布尔运算


- **`.gitattributes` 的二进制类型表**已预置常见前端资源（woff2/ico/webp），
  新增其他类型时记得补，否则 `* text=auto eol=lf` 会去归一化二进制文件。

### 前端失败路径的残留取舍（闸门 A 收尾一轮之后）

- **页面在有缓存时返回 200，这是有意的，不是待办。** 实测页面级 ISR 和
  `fetch` 的 Data Cache **都是** stale-while-revalidate，抛出去的异常被吞成
  一行日志。结论是：只要页面还有一份能用的缓存，它就不该返回 500 ——
  缓存里的数字是真的，`数据截至 <date>` 也是真的。
  状态码归 `/api/health`（不带缓存，实测源死后稳定 503），已接进
  `keepalive.yml`。**冷缓存**那条路页面仍然抛 500。

- **冷缓存那次 500 的正文是客户端渲染的。** 响应体是 Next 的
  `__next_error__` 文档，preload 了 `app/error-*.js` 并带 digest，
  浏览器水合后才渲染出「数据暂不可用」——`curl` 或关掉 JS 会拿到一个空的 500。
  要连正文一起服务端渲染，得把 `/` 改成 Route Handler 自己吐 HTML，
  那会丢掉 RSC。不值得。

- **页面丢掉了整页的 CDN 边缘缓存**（`force-dynamic`），换来「陈旧黄条永远
  说真话」。出站流量仍接近零（实测连续 5 次请求只打 6 次数据源）。
  真要把边缘缓存拿回来，得等一个能「再生失败时让缓存条目过期」的钩子，
  Next 目前没有。

- **Lighthouse ≥ 95 尚未实测**（§11 M7 验收）。预览部署挂在 Vercel 的
  SSO 保护后面，跑不了外部审计；要在**生产** URL 上跑一次。

- **陈旧黄条的探测延迟从 ~1 天放宽到 7 个日历日**（2026-09-22，§10.6）。
  旧判据「>1 个交易日」每天收盘后到管道写入之间、以及整个周末假日都会亮，
  数据完全正常 —— 一条天天出现的告警等于没有告警，所以这个交换是划算的：
  **用探测延迟换可信度**。要注意它换掉的到底是什么：
  自动探测器（`invariants.sql` 的「管道不得静默停摆」，容忍 1 个 session）
  没有变，但它由 `keepalive.yml` 跑 —— 而「GitHub 因 60 天无活动停用全部
  workflow」那一类故障会**同时**掐掉 keepalive 和 daily，此时没有任何自动
  断言会执行，黄条就是最后一道防线，延迟也就实打实是 7 天。
  真正的解是下面那条 `HEALTHCHECK_URL`（外部的 dead-man's switch 才能探测
  「什么都没跑」），配上之后这条延迟就不再重要。

- **`HEALTHCHECK_URL` 未配置**（§7.2.1 的 dead-man's switch）。
  它需要一个 healthchecks.io 之类的外部账号，得由人去开。
  没配时 `daily.yml` 静默跳过那一步 —— 也就是说「管道整个不复存在」
  这一类故障目前**没有探测器**，只有 `keepalive.yml` 每天那次站点健康检查。

- **为受 Vercel Deployment Protection 保护的 production 配置健康检查 bypass。**
  `keepalive.yml` 与 daily 的按需重验证已在 GitHub secret
  `VERCEL_AUTOMATION_BYPASS_SECRET` 存在时发送 `x-vercel-protection-bypass`；需由项目管理员在 Vercel 创建一个仅供 CI 使用的
  Protection Bypass for Automation secret，并同步到 GitHub。否则若 production 开启
  Vercel Authentication / Password Protection，健康检查会在到达 `/api/health` 前被拦住。

## 随时

- ~~**Action 的 SHA 钉版本会腐烂。**~~ **2026-09-21 已还。** 那个信号机制起作用了：
  dependabot 开了三个 PR，全部处理完（checkout v4.2.2 → v7.0.1、setup-uv v5.3.1 →
  v10.1.0、gitleaks-action v2.3.7 → v3.0.0），并顺手把 dependabot 没覆盖到的
  `setup-node` v4.1.0 → v7.0.0、`upload-artifact` v4.4.3 → v7.0.1 一起升了 ——
  **Node 20 已于 2026-09-16 从 runner 上移除**，留在 v4 的那几个当时只是靠 runner
  强制回退到 Node 24 才跑得起来，CI 每个 job 都在打弃用告警。
  三个 dependabot SHA 与上游 tag 逐一核对过；升 gitleaks 之后单独做了一次
  **告警测试**（一条会被命中的探针 → `secrets` 必须红），因为一个只会「不报错」的
  密钥扫描器，绿灯恰恰是最危险的那种。
- **`requires-python = ">=3.13"`。** 设计文档 §14 写的是 Python 3.12。
  已收紧到 3.13 与本机、CI、`uv.lock` 的解析标记一致 ——
  声明一个从来没被测过的 3.12 支持，是一句没人验证的承诺。
- **`sharp` 的 libvips/libheif 漏洞**（`npm audit` 高危）。它是 Next 的
  可选依赖，本站**不用 `next/image`**，所以不在实际路径上。
  Next 自己钉的版本，只能等上游升。
- **`heartbeat` 里的 `.heartbeat` 提交会打断正在跑的分支。** 这一轮为了验证备份，
  手动 dispatch 了七八次，每次都往当时的分支推一个心跳 commit，于是本地 push
  接连被拒。不影响正确性，但下次要在分支上反复 dispatch 它之前，
  记得先想到这一点（或者把那次提交跳过）。
- **Next 15.x 仍带着有漏洞的 `postcss`**（`npm audit` 说要升到 16.x 才干净）。
  那是构建期依赖，输入是我们自己仓库里的 CSS。升 Next 16 是一次单独的动作，
  不塞进这个 PR。
- **全池表格同时挂着三个名字。** 冻结表头那一轮给可滚动的框加了
  `role="region" aria-label="全池速览（…）"`，而 `page.tsx` 的 sr-only `<h2>`
  与 `<caption>` 已经各有一个名字；首页因此出现同名嵌套 landmark，
  `/states` 里那个名字还是错的（那张表在「部分标的缺失」的演示块下，
  却自称「全池速览」）。caption 早就是同样的硬编码写法，所以不是这一轮引入的。
  想收敛成一份真相：给 caption 一个 id，region 改用 `aria-labelledby` 指过去。
  不阻塞 —— 不违反 §10.4 的可访问性条款。

## M6（前端）开始时第一件事 —— ~~已还~~

- ~~**把 Vercel 的键位加回 `.env.example`**~~ **M6 已还。**
  `VERCEL_TOKEN` / `VERCEL_ORG_ID` / `VERCEL_PROJECT_ID` 与
  `REVALIDATE_TOKEN` 都已加回，值一律写成占位符 ——
  真值从本地 `.env` 读。

## M11 留下的

- **精简 `docs/reviews/M11.md`。** 第 9 轮的审查者指出它约 40% 是自我叙事
  （「这一轮真正的教训」整节 22 行、对自己出错率的评语、同一段故事讲两遍），
  而 `AGENTS.md` 要求的「发现 → 处置」本体只占一部分。**记录比被记录的东西还长。**
  骨架（需求出处 / 做成了什么 / 各轮发现表 / 判定为不修的 / 验证）保留，其余可砍。
- **`docs/reviews/M9.md` 没有闸门 B 记录**（全文零个 `codex`）。要么那一道没跑，
  要么跑了没记 —— 两种都违反约定，需要查清并补记或标注。
- **`AGENTS.md` 有约六成篇幅在讲「怎么审自己」**（review 闸门 + Git 工作流）。
  流程文本正在挤占约定文本，值得一次瘦身。
- **「每轮闸门 A 都要 2–3 个并行 agent」还是「只有首轮要」** —— 文档按字面是前者，
  而 M11 的第 2–8 轮都只派了 1 个。两种读法成本差 3 倍，需要明确一种。

## M12 留下的

- **窗口最左端那 20 天的 metrics 行会被写成全 NULL 覆盖进库**（pre-existing，
  main 上代码相同，**不是 M12 引入的**）。`run_daily.py` 的
  `metrics = [r for r in metrics if r["date"] >= write_from]` 在日常跑里
  `write_from == start`，于是 `_gate` 打 NULL 的那 20 天照样进 `upsert_metrics`，
  而 `store.py` 的 `_upsert` 是 `set c = excluded.c`（不是 COALESCE）。
  窗口每天右移，这些天随后永久掉出窗口，**NULL 就留下了**。
  `invariants.sql` 的名次对账只查 `max(date)`，抓不到它。
  实测确认：60 session × 17 只 → 最左那天 `mom_20`/`rsi_14`/`ema_60`/`alpha` 全为 None。
- **`test_calendar_gate.py` 的 `SETTLE = 60`** 是喂给被测函数的参数、不是配置拷贝，
  所以本轮没动。但它和 `config/app.yaml` 的 330 摆在一起容易被误读，值得重命名。
- **GitHub cron 的延迟（实测 3–3.6h）是整张落点表的地基。** 落点表那 28 格只按
  `DELAYS_HOURS = (0, 3)` 绑；截止时刻那条（`TestTheVendorDeadlineHasSomethingToLandOn`）
  已按 15 分钟粒度扫 0–4h。延迟一变，`daily.yml` 的散文与那张表会先失真。
- **探针是临时的，用完要删。** `.github/workflows/vendor-probe.yml`、
  `pipeline/vendor_probe.py`、`pipeline/tests/test_vendor_probe.py`（`docs/probe/` 只在 runner 上生成，不在仓库里）。
  跑够两周后：算「17 只全部结算完」的时刻分布 → 用它重定 `settle_minutes` 与
  `vendor_deadline_et`（现在这两个数之间只有 15 分钟余量，且建立在一天的
  两个观测点上）→ 然后删掉上面三样。
- **`daily.yml` 的落点表只验到 4 小时延迟。** 闸门 A 第 3 轮实测：延迟 >4h 时
  开始出现单跑/零跑格（2026-03-09 延迟 5h 只剩 1 跑、6h 归零）。
  而 `0 22` 那条注释声称自己是为「>3.5h」准备的 —— 这个区间没有任何断言。
- **闸门 A 第 5 轮的测试缺口（代码现在是对的，回归时 CI 不会红）。**
  ① `run_daily.py` 结构性 / 意外空洞分流里「意外空洞 → `partial`」这个方向没有端到端测试
  —— 「全部算结构性」与「`warm is None` 静音」两个变异体都活着；
  ② 探针 `main()` 零测试 —— D1 改回 `sessions[-1]`、`MAX_SESSION_AGE` 改 30 天都不红；
  ③ D6 的测试太松 —— `start` 只往前推 1 天、`_prior_bars` 的 `<` 改 `<=`、
  多传一个 yfinance kwarg，三个变异体都活着。
- **有标的落后、同时又有下游 `partial` 时，日志与退出码说反。** 消息里写着
  「当天仍有后续跑，不告警」，`exit_code` 却是 1（`partial` 盖掉了宽限）。
  只影响日志。修法：宽限那半句在收尾时按最终状态补，而不是在分支里当场写。
- **截止之后能告警的跑，在若干格里只有 1 跑**（如 EDT 准时只有 `30 3`）。
  它一条单独被 GitHub 丢掉或迟到过午夜，当天就零告警；
  次日整窗重抓会补数据，故障持续则次日照常告警 —— 是告警推迟一天，不是丢数据。
  枚举与测试都假设 7 条 cron 延迟相同。
- 两个 `checkout` 都没设 `persist-credentials: false`（token 只读，风险低，与其余 workflow 一致）。
- **M13 已还**（`docs/provisional-close.md`）：force / backfill 在放行前挑到今天的 session
  （连同 `vendor_grace` 限定为「session 就是今天」）；「跨午夜 → 永久丢失」措辞
  （现在是「转为定稿跑」）；闸门 A 第 7 轮的四条文案项（§10.5 → §10.6 错号、闸门 3 那条
  的截止后状态、测试 docstring 引旧表、「三处」→「四处」）。

## M13 留下的

- **早上的定稿跑会反复重跑「缺行」的日子。** 判据是 `_final_rows < 全池`，所以某天有一只
  两个源都没给（或被闸门 4 剔除、或降级 Stooq 而 Stooq 晚一天）时，两条早上 cron 每天
  （含周末）都会整窗重抓并 exit 1 —— 告警重复，也多了几次「限流 → 整窗降级 Stooq」的机会。
  不静默，下一次好跑就自愈。若嫌吵：判据收窄为「库里该日有 `preliminary` 行」。
- **`ok_preliminary` 盖住 `ok_events_stale` 时，`invariants.sql`「ok_events_stale 的那一跑
  不得发布事件倒计时」看不到这一跑。** 代码照样把事件列写 NULL，不会出错数据，只是少一道探测。
- **`_same_price` 不比 `open` / `volume`。** 21:30 定稿到 ~22:15 结算之间写下的定稿行，
  `Open` / `Volume` 可能还没定（M12 实测 Open 会变）。两者都不进指标与前端。
- **`run_invariants` 在某条断言报错后不 rollback**（pre-existing）：连接是 autocommit=False，
  后面每一条都报「current transaction is aborted」，一条真错埋在一串假违规里。
- **早上两跑 exit 0 也会 ping dead-man**，于是「晚间几跑全没触发」会被早上的 ping 盖住；
  「管道不得静默停摆」那条不变式仍会抓到，只是晚一天。
- `_tidy_yfinance` 不裁 `end` 之后的日期。定稿跑现在常在盘中跑，而 yfinance 的 `end`
  是开区间，所以目前只是防御性的缺口。
- 分钟线的 `in_session` 没有开盘下界，靠 `prepost=False` 保证不混进盘前。
- 触发器那条不变式只查「挂没挂对」，不查函数体：有人 `create or replace` 把
  `keep_final_prices` 改成直接 `return new`，它照样通过。可以比 `pg_proc.prosrc` 的哈希。
- 定稿跑因为别的标的被触发，而某只标的那天库里**已经是定稿**、这一跑却日线与分钟线都拿不到
  （要 Yahoo 丢掉一根已经给过的日线）→ 它被判落后、那天指标写成 NULL、榜单剔掉它。exit 1，
  下一次好跑重算回来。沿用只认临时行；要覆盖这种情况，得把库里的定稿行也当兜底带回来。
- `provisional-close.md` §4「沿用」那段少写了一个条件：只对窗口来自 yfinance、且库里那一行
  本身也是 yfinance 的标的成立（代码与测试已经钉住，文档没写）。

## M14 留下的

- ~~**【SERIOUS，pre-existing，建议作为下一个里程碑】第二意见把 Stooq 还没有的那一天当成「一致」。**~~ **M15 已还**（`docs/reviews/M15.md`）。以下是当时的描述：
  `cross_source_gap` 按 `(symbol, date)` 内连接；Stooq 有历史、还没有当天（夜里的常态）时，
  被标记的当天那行在连接里消失，`worst` 只在历史上算出 ≈0 → 放行，脏行留在 frame 里。
  闸门 A 第 2 轮用真的 `fetch_window` 复现：当天 close=0.01、Stooq 只给 D0/D1 →
  `rejected=()`、`cross_source_max_diff={'ORCL': 0.0}`。截止之后或次日定稿跑里，这行以
  `preliminary=False` 写进库、进当天指标与榜单（状态是 `partial`，会告警，但毒数据照写）。
  违反 §7.2 闸门 4「备源不同意（或拿不到）→ 剔除」。修法：被标记的日子必须都在重叠里，
  不在就按 NaN（拿不到）处理。M14 的测试用的 Stooq 桩一律返回空，所以没撞上；修的时候要补
  「Stooq 有历史、没有当天」的桩。2026-10-12 那晚日志是 `ORCL=nan%`，即 Stooq 一行都没给，
  所以那一跑没有踩到这条。
- `TestHalfBarEndToEnd._setup` 用 `a[3].sleep` 关节流，依赖 `budget` 是第 4 个位置参数。
- `_ROW_LOCAL_ISSUES` 与 `check_sanity` 各写一份问题名字面量；改名只有变异测试能抓到。
- `skills/review-gate/SKILL.md` 说只读沙盒里 `ruff check` / `ruff format --check` 实测跑得了（2026-09-24）；
  M14 闸门 B（2026-10-13）两者都因 `.ruff_cache` 初始化失败（os error 5）没跑成。表格那一格要改成「时好时坏」。

- `half_bars` 的说明只写标的名，不写被丢那一行的问题原文；若那一天以 `stale_vendor` 收尾，
  这条说明是「一根脏行被丢过」的唯一痕迹。可以把 `SanityIssue` 文本一并带出来。
- `run_once` 从不传 `corporate_action_dates`（pre-existing）：当天拆股 → 日线跳变 →
  走第二意见；分钟线回退同样会被跳变挡住。只是延迟，不是错数。
- 21:30–22:30 之间拿到的**干净**日线按 M13 记为定稿，而 M12 实测 Yahoo 22:15 前后才结算完
  （`Open` 还在变）。一跑 `ok` 之后后续跑记 `skipped_already_done`，那根 Open 不会再被修正。
  pre-existing M13 行为；Open 不进指标，影响面只在展示。
- 宽限期内「当天日线行内不一致」的那一跑，以前会顺带拿 Stooq 把**整个窗口**比一遍；
  现在不问了。这本来就不是闸门 4 的设计职责（没有当天问题的日子从来不比），所以不算回归，
  但一个**自身没越过 50% 跳变线的**坏历史行，因此少了一次被偶然比出来的机会。

## M15 留下的

- 覆盖不全时 `cross_source_max_diff` 被写成 NaN，日志只剩 `MU=nan%`，分不清是「没比到」还是「真不一致」；
  应把没比到的日子（`flagged - compared`）带进说明。
- §7.2 新那条写「前一天与当天」，更准的是「前一天与被标记的那一天」（跳变对可以在窗口任何位置）。
- 闸门 4 的跳变看 `close`，第二意见比 `adj_close`（pre-existing）：坏的原始 close 配正常的 adj_close 会被
  「确认」照写；坏的 adj_close（指标用的正是它）配正常的 close 不会被跳变标记。
- 行内问题（OHLC 不一致、`volume<0`）只要 adj_close 与 Stooq 一致就放行，那一行照写（pre-existing）。
- `worst` 仍取整窗最大值：历史上 yfinance 与 Stooq 复权口径漂移超过 2% 时，被标记那天完全一致也会被剔除
  （pre-existing；M15 只收紧覆盖，没收窄比较范围）。
- 跨 NaN close 的跳变检测不到（比值是 NaN，pre-existing）；yfinance 若给出重复日期，merge 成笛卡尔积。
- `flagged` 与 `gap["date"]` 靠同一种日期类型才对得上；没有断言守着。类型若变，是**失败即关**（全剔除），不是放行。

## M17 留下的（收益分布设计稿，`docs/add-return-distribution.md`）

- 窗口里一根**真实存在**的历史坏 bar 会让该标的连续数年 `bad_bar`（§2.4 规则 5）；需要时加人工豁免途径（按日期登记、带理由）。
- 只要有一只标的处于可重试状态，daily 的每次触发都会重抓（§8）；若实测触发 Yahoo 限流，加「同一个 D 的可重试重算每天最多 N 次」的退避。
- Stooq 定稿的那一天，`prices_daily.close` 为 NULL，分布记 `source_mismatch`，这个 D 内不会自愈，workflow 全天红（§2.4 规则 3）；处理办法待定（例如改为终态的单独状态）。
- 停用标的的旧行与 `spec_hash` 变更同日发生时，不变式 3 可能红；出现时手工清理。
- `daily.yml` 的 `setup-uv` 开着 `enable-cache: true`，与 `create-project.md` §8.3「持写库凭证的 job 不用 `actions/cache`」相冲突（既有问题，M17 第 10 轮发现；分布 workflow 不照抄）。
- D 的收盘价若在 daily 定稿之后才变（或 daily 整窗换 Stooq 把 D 的 `close` 重写成 NULL），`prices_daily.close` 停在旧值直到下一个交易日的整窗重写，期间分布记 `source_mismatch` / 不变式 4 红（响亮；M17 第 13 轮）。
- 分布时刻表缺一条排期测试：每种 DST 与 cron 迟到情形下，至少一跑落在 D 当晚 22:30 ET 之后、至少一跑落在 D+1 日 09:00 ET 之后（仿 `TestTheVendorDeadlineHasSomethingToLandOn`；M18 实现时补）。
- 分布窗口检查拦不住恰好 2:1 或 3:2 的漏调拆股（Close 与 AdjClose 同时漏调、`f` 不变，跳变 `< ln 2`；阈值不能再紧，否则 NFLX 2022-04-20 的真实 −35% 会被误拒）。候选：与 `prices_daily.adj_close` 在重叠的约 400 根上核对比值恒定（M17 第 14 轮）。
- 拆股生效日是 D+1 时，Yahoo 上午就按拆股调整了 D 的 `Close`，而 `prices_daily.close` 要等 D+1 晚间才重写：上午复核记 `source_mismatch`、不覆盖晚间的行（数据不错），workflow 从上午红到 D+1 算出（响亮的误报；候选：复核时遇到 `symbol_events` 里 D+1 的拆股就跳过收盘价对账）。
- 交易所临时休市若 `pandas_market_calendars` 尚未收录，17 只全部记 `missing_session`（响亮；daily 的会话同步同样受影响，升级日历包即可）。
- ~~闸门 B 第 5 跑的 minor~~（M19 已落实：§5.2 三层对应的分位数、§6.1 纵轴；抓取起止日期由 `sessions_until` 的首末交易日给出，AdjClose 缺失的行在 `yfinance_frame` 里被丢掉、由日期集合检查记 `missing_session`，M18 有测试）：§2.2/§8 写明「按交易日历算出的抓取起止日期」怎么传给 `yfinance_frame`，并确认 AdjClose 缺失行被日期集合检查识别为缺口；§5.2 写明三层区间分别是 `q25–q75`、`q10–q90`、`q025–q975`；§6.1 规定方法论技能曲线的 y 轴范围与百分比刻度。
- `codex exec` 会自动加载工作目录里的 `AGENTS.md` 作为它自己的指令，于是闸门 B 屡屡变成「调度者」（M17、M18 都撞上）。M18 的做法是在本地克隆里只把工作区的 `AGENTS.md`/`CLAUDE.md` 改名再跑；值得写进 `skills/review-gate/SKILL.md`（改 skill 会重新武装闸门，单独一个小里程碑做）。

## M20 留下的（去漂移、对称刻度、表格 80% / 95%）

- 1152 宽视口下，单元格用微软雅黑（中文 Windows 上 `system-ui` 即微软雅黑 UI）渲染时全池表格有 1px 横向溢出（`scrollWidth` 1074 / `clientWidth` 1073）；其余字体与 1280 宽无。候选：`.dist-nums` 列间距或 `.dense` 内边距略收。
- 小图纵轴是全池共用的 `±M`，用真实数据时 MU 30 日 95% 上沿把它撑到 ±100%，QQQ、MSFT、COST 的扇面被压成贴着 0 线的一条（2026-12-09 线上数据实测）。候选：按所选区间层（例如只看 50% / 80%）重算量程的开关（待用户决定，M21）。

## M22 留下的（Vercel Schedules 准时触发，`docs/add-vercel-schedule-trigger.md`）

- **把 `MARKME_DB_URL`（与 `REVALIDATE_TOKEN`）移进只允许 `main` 部署的 GitHub Environment**，daily / distribution 用 `environment:` 取。
  这样「只有 `main` 拿写库凭证」成为服务端保证：`GITHUB_DISPATCH_TOKEN` 泄露时，在别的分支上 dispatch 拿不到写库凭证（§3.5）。
  在 workflow YAML 里判 `github.ref` 不够 —— 分支能改自己的 YAML。
- **触发链路的监控**：PAT 过期或 Vercel 侧出问题时 dispatch 全部 502，系统静默退回「只有迟到的 GitHub cron」。
  候选：keepalive 查最近一个交易日晚间有没有 `event == workflow_dispatch` 的 daily 跑；PAT 到期前的提醒。
- **`CRON_SECRET` 泄露时的限速**：每次 dispatch 在定稿前都会重抓 Yahoo（并发组把速率压在约 1–2 分钟一跑）。
  候选：route 只在 §3.3 各槽之后约 20 分钟内放行，其余时间 429；时刻表与测试共用一份。
- （pre-existing，M22 闸门 A 第 6 轮顺带发现）`heartbeat.yml` 把 `public` + `private` 的 `pg_dump` 作为 artifact 保留 90 天；
  public repo 的 artifact 任何登录 GitHub 的人都能下载。`public` 本来就对 anon 可读，`private` 只有 `runs` / `fetch_state` / `macro_fetch_state`（运行记录；`heartbeat.yml` 第 99 行的注释「private 两张」已过时），
  敏感度低；若以后 `private` 里放进更敏感的东西，备份要加密或改存处。
- `create-project.md` §8.5 触发凭证泄露处置的措辞（M22 闸门 A 第 7 轮 minor，都不改变处置结论）：
  第 4 步「结论是 `ok`」混了两层 —— `cancelled` 是 GitHub 的 run 结论，`ok` / `skipped_*` / `partial` 是管道状态（看日志或 `private.runs`，跳过的跑在 GitHub 上照样是 success）；
  第 5 步「不变式只看最新的 D」不准（单调、有限、30 行三条扫全表，只有收盘对账与可重试状态看最新 D），结论不变；
  行数核对「启用标的数 × 30」在窗口内增删过标的时，旧日期的期望值不同。
- （pre-existing，M22 实现闸门 A 顺带发现）`web/app/api/revalidate/route.ts` 用 `!==` 比较 token（非恒定时间）；`web/middleware.ts` 的 matcher 前瞻 `api` 也排除了 `/apixyz` 这类非 `/api/` 路径。

## M23 留下的（小图 ↔ 表格行定位，`docs/add-card-row-link.md`）

- **首页 HTML 体积已贴线**：分布增量 248,104 / 250,000 B（2026-12-11 实测）。数据变长（更多标的、更长的数字）就会越线。
  候选：给小图与表格的服务端输出找出能共享的部分（像 M21 的 `<symbol>`），或者重新评估 250 KB 这条线本身。
- **完整的变异测试没有跑完**：系统因内存不足停掉了那次后台任务。闸门复核过程中逐个核对过 7 个变异（去掉 pushState、pushState 挪到两个方向的滚动之后、先 focus 后设 tabIndex、回流与摘类的顺序、去掉 clientTop、鼠标定位也记出发点），都能抓到；
  规格 §5 列的其余几项（去掉焦点、去掉修饰键判断、去掉 `matchMedia` 门槛、`jumpEnabled` 放宽）还没在本机逐个跑过。
- **非 Chrome 浏览器与读屏软件实测**：本机没有 Firefox / WebKit 的 Playwright 浏览器，也没有 NVDA。
- **脚本加载失败时的死控件**：入口由 `@media (scripting: enabled)` 决定，不由脚本初始化成功决定（规格 §4.4，已接受）。
- 「数据缺失」行闪烁时，钉住的那句文案自带不透明底色，会在闪的格子里留下一块深色（装饰层面）。

## M24 留下的（上次 FOMC 的结果，`docs/add-fomc-outcome.md`）

- **会后空档可以缩短但消不掉。** `macro.yml` 仍靠 GitHub cron（实测迟到数小时），可以像 M22 那样改由 Vercel Schedules 准时触发，
  或在每场例会后加跑；纽约联储在 E+2 09:00 ET 才发布 E+1 那一行，所以最好也只能把空档压到约一天半。
  用户 2026-12-11 决定先观察现有 workflow 自己追上 12-10 那次加息的过程，再决定做不做。
- **`history_start` 只能往前调**（M24 闸门 A 第 2 轮）。`change_kind` 由管道在每次抓取的窗口上重算，窗口首行一律为空；
  而库里不删旧行。若把 `config/macro.yaml` 的 `history_start` 往后调到某次变动的生效日，那一行的 `change_kind` 会被改写为空，
  「上次变动」会丢掉它，「上次 FOMC」会把那场会读成「维持不变」。候选：在配置注释里写明，或在管道里拒绝比库内最早一行更晚的 `history_start`。
- （pre-existing，M24 闸门 A 复核时顺带发现）美联储日程页若出现单日的 `(unscheduled)` 行，`parse_fomc` 的 `_DAYS_RE` 只认 `d-d`，
  会整页拒收，日程停在旧版直到被标陈旧（14 天）。符合「宁可拒收」，但紧急会议真发生时日程会停摆两周；留待观察。

## M25 留下的（缺下次财报日时每天刷新事件）

- ~~**`last_event_fetch_at` 按 UTC 取日期，周刷新被推迟一周。**~~ **M26 已还常规情形**（`docs/reviews/M26.md`）。以下是当时的描述：
  `private.fetch_state.last_event_fetch_at` 存的是 `now()`，读回时 `::date` 按 UTC 取日期（`pipeline/store.py` 的 `touch_fetch_state`、
  `run_daily.py` 的读取）。daily 跑在 UTC 零点之后时，记下的日期比 session 晚一天，
  于是 `should_refresh` 的「7 天内抓过就跳过」会把每周刷新推迟到再下一周（MU：12-17 报完记成 12-18，12-24 被跳过）。
  修法候选：存 session_date 而不是 `now()`，或把比较改为 `< 6`。
  M26 改为读取时按美东取日期，覆盖了 21:45 ET 定稿跑这一常态。
- **（M26 剩下的）抓取若发生在美东午夜之后，记下的日期仍是 session + 1。** 事件由该 session 第一个不跳过的跑抓取；
  若那一跑在美东次日（次日 09:00 / 11:00 ET 的补定稿跑、或 Vercel 触发失效后迟到 5–10 小时的 GitHub cron），
  下一次周抓仍会推迟一周。罕见，且「缺下次财报日」那条每日触发不受影响。
  彻底修法是存 `session_date` 而不是 `now()`：改变 `last_event_fetch_at` 的语义（「最近一次尝试抓取的时刻」），是契约改动，单独做。
- ~~**新 SQL 没有测试。**~~ **M26 已还**：假游标测试 `pipeline/tests/test_refresh_events.py`。
  真库上的语义仍测不到（CI 无 Postgres），兜底是 keepalive 的不变式。
- （pre-existing，M26 闸门 A 顺带发现）不变式用 `current_date`（UTC），keepalive 在 06:23Z 跑时 UTC 日期已是美东 + 1，
  所以「10 天宽限」实际约 9 个美东日。目前只让告警早一天，留待观察。
