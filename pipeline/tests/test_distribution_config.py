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
    assert cfg.enabled is False  # 上线前必须是 false（§9 步骤 3 用单独的 PR 改）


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
    """上线前不得混进 keepalive 跑的 invariants.sql（表不存在会让它天天红）。"""
    assert "distribution_daily" not in INVARIANTS_SQL.read_text(encoding="utf-8")


def test_view_hardcodes_table_horizon() -> None:
    """v_distribution_latest 里 10 日的标量列写死了 10；改 table_horizon 必须跟一个迁移。"""
    sql = (
        Path(__file__).resolve().parents[2]
        / "supabase"
        / "migrations"
        / "0005_return_distribution.sql"
    ).read_text(encoding="utf-8")
    h = load_distribution_config().table_horizon
    assert f"filter (where dd.horizon = {h}) as p_touch_up5_{h}" in sql
    assert "q50_" not in sql
