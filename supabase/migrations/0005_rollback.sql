-- 0005 的回滚：撤掉收益分布（docs/add-return-distribution.md，M18）。
--
-- **先撤代码、把仓库变量 DISTRIBUTION_ENABLED 与 config/distribution.yaml 的 enabled 设回 false，
-- 再跑本文件。** 反过来的话，distribution workflow 会撞上不存在的表。前端是软失败的，页面本身不会挂。
--
-- 触发器随表一起 drop；`touch_computed_at()` 是 0001 的函数，**不在这里动它**。
-- 上线 PR 之后再回滚：先撤掉授权矩阵里新表与视图的条目、以及 keepalive 对 invariants_distribution.sql
-- 的调用，再跑本文件 —— 否则 has_table_privilege 会因为关系不存在而让主不变式整条报错。

begin;

drop view if exists v_distribution_latest;
drop table if exists distribution_daily;

notify pgrst, 'reload schema';

commit;
