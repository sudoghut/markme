"""``config/distribution.yaml`` 与分布不变式文件的测试（不连库）。"""

from __future__ import annotations

import json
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


def test_distribution_invariants_not_in_keepalive_file() -> None:
    """分布的**数据**断言始终留在 invariants_distribution.sql（§8）：主文件里只有授权矩阵的条目。"""
    main = {a.name for a in parse_invariants(INVARIANTS_SQL)}
    dist = {a.name for a in parse_invariants(DIST_SQL)}
    assert not (main & dist)
    assert not any("distribution_daily" in n for n in main)


def test_keepalive_runs_distribution_invariants() -> None:
    """上线后 keepalive 也跑分布的不变式（§9 上线步骤 3）。"""
    wf = (
        Path(__file__).resolve().parents[2] / ".github" / "workflows" / "keepalive.yml"
    ).read_text(encoding="utf-8")
    assert "check_invariants --file distribution" in wf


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
