"""``config/distribution.yaml`` 与分布不变式文件的测试（不连库）。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from pipeline.distribution.config import DistributionConfig, load_distribution_config
from pipeline.distribution.model import MIN_BARS
from pipeline.errors import ConfigError
from pipeline.invariants import INVARIANTS_SQL, parse_invariants

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "close_anchor" / "expected.json"
DIST_SQL = ROOT / "supabase" / "invariants_distribution.sql"


def test_real_config_loads() -> None:
    cfg = load_distribution_config()
    assert cfg.lookback_bars >= MIN_BARS
    assert cfg.enabled is True  # 已上线（§9 步骤 3 的上线 PR）


def test_spec_hash_copied_from_fixture() -> None:
    """``spec_hash`` 照抄夹具，不自己算（§3.2）。"""
    assert (
        load_distribution_config().spec_hash
        == json.loads(FIXTURE.read_text(encoding="utf-8"))["spec_hash"]
    )


def test_spec_hash_matches_frontend_drift_constant() -> None:
    """M20（§4.2、§9）：前端选漂移句用的常量 ``DRIFT_REMOVED_SPEC`` = 现在跑的模型的 spec_hash。"""
    src = (ROOT / "web" / "lib" / "distribution.ts").read_text(encoding="utf-8")
    m = re.search(r'export const DRIFT_REMOVED_SPEC = "([0-9a-f]{64})";', src)
    assert m, "web/lib/distribution.ts 里找不到 DRIFT_REMOVED_SPEC"
    assert m.group(1) == load_distribution_config().spec_hash


def test_lookback_below_min_bars_rejected(tmp_path: Path) -> None:
    raw = yaml.safe_load((ROOT / "config" / "distribution.yaml").read_text(encoding="utf-8"))
    raw["lookback_bars"] = MIN_BARS - 1
    with pytest.raises((ConfigError, ValueError)):
        DistributionConfig.model_validate(raw)


def test_unknown_key_rejected() -> None:
    raw = yaml.safe_load((ROOT / "config" / "distribution.yaml").read_text(encoding="utf-8"))
    raw["z_w"] = 1000  # 模型常数不进 YAML（§2.1）
    with pytest.raises(ValueError):
        DistributionConfig.model_validate(raw)


#: invariants_distribution.sql 的断言条数（与 test_invariants.py 的 EXPECTED_ASSERTIONS 同一个道理：
#: 少一条断言没有任何症状，改这个数应当是一次自觉的动作）。
EXPECTED_DISTRIBUTION_ASSERTIONS = 6


def test_distribution_invariants_parse() -> None:
    a = parse_invariants(DIST_SQL)
    assert len(a) == EXPECTED_DISTRIBUTION_ASSERTIONS
    names = [x.name for x in a]
    assert len(set(names)) == len(names)
    assert all("select" in x.sql.lower() for x in a)


def test_distribution_data_assertions_stay_in_own_file() -> None:
    """分布的**数据**断言始终留在 invariants_distribution.sql（§8）：主文件里提到分布表或视图的，
    只能是「必需的授权不得消失」那一条（授权矩阵），而且只能经 ``has_table_privilege`` 引用 ——
    看的是 SQL 正文，不只是断言名（换个名字复制一条数据断言进来也会被抓到）。"""
    objs = ("distribution_daily", "v_distribution_latest")
    main = parse_invariants(INVARIANTS_SQL)
    mentioning = [a for a in main if any(o in a.sql.lower() for o in objs)]
    assert [a.name for a in mentioning] == [
        "必需的授权不得消失 —— anon 的读与 pipeline_writer 的写"
    ]
    body = mentioning[0].sql
    # 去掉授权矩阵的 values 里带引号的名字与 has_table_privilege(...) 调用之后，不得再出现这两个对象
    stripped = "\n".join(line.split("--", 1)[0] for line in body.splitlines())  # 去掉注释
    stripped = re.sub(r"has_table_privilege\([^)]*\)", "", stripped)
    stripped = re.sub(r"'[^']*'", "", stripped)
    assert not any(o in stripped.lower() for o in objs), stripped
    # 授权条目确实在（0005 的 6 条 GRANT + writer 无 DELETE 的否定式）
    for row in (
        "('anon',            'distribution_daily',    'SELECT')",
        "('anon',            'v_distribution_latest', 'SELECT')",
        "('pipeline_writer', 'distribution_daily',    'SELECT')",
        "('pipeline_writer', 'distribution_daily',    'INSERT')",
        "('pipeline_writer', 'distribution_daily',    'UPDATE')",
        "('pipeline_writer', 'v_distribution_latest', 'SELECT')",
    ):
        assert row in body, row
    assert "has_table_privilege('pipeline_writer', 'distribution_daily', 'DELETE')" in body
    assert not ({a.name for a in main} & {a.name for a in parse_invariants(DIST_SQL)})


def test_keepalive_runs_distribution_invariants_last() -> None:
    """上线后 keepalive 也跑分布的不变式，而且是**最后一步、带 !cancelled()**：
    它连红时不能跳过 anon 越权测试与健康检查，前面失败时它也照样跑（§8）。"""
    wf = yaml.safe_load(
        (Path(__file__).resolve().parents[2] / ".github" / "workflows" / "keepalive.yml").read_text(
            encoding="utf-8"
        )
    )
    (job,) = wf["jobs"].values()
    last = job["steps"][-1]
    assert "check_invariants --file distribution" in last["run"]
    assert last.get("if") == "${{ !cancelled() }}"
    assert "continue-on-error" not in last
    others = [
        st
        for st in job["steps"][:-1]
        if "check_invariants --file distribution" in str(st.get("run", ""))
    ]
    assert others == []


def test_view_omits_direction_fields() -> None:
    """v_distribution_latest 不提供 q50 与触及概率（§0.1、§5.4）：前端读不到，就画不出方向读数。"""
    sql = (
        Path(__file__).resolve().parents[2]
        / "supabase"
        / "migrations"
        / "0005_return_distribution.sql"
    ).read_text(encoding="utf-8")
    view = sql.split("create view v_distribution_latest", 1)
    assert len(view) == 2
    body = view[1].split(";", 1)[0]
    # 去掉 SQL 注释再断言：注释里解释「不提供 q50」，断言不能命中解释文字。
    body = "\n".join(line.split("--", 1)[0] for line in body.splitlines())
    assert "q975" in body  # 作用域确实是视图的选择列表
    for col in ("q50", "q05", "q95", "p_touch"):
        assert col not in body, col
