"""markme 的 F̃_h 与 low-buy 参考实现等价（docs/add-return-distribution.md §0.2）。

夹具从 low-buy 硬拷贝（AGENTS.md「独立性」允许的第三类硬拷贝），**不要手改**：
``expected.json`` 记着生成它的 low-buy 提交与 ``spec_hash``。low-buy 一侧改了口径、
重新导出夹具，这里就照抄新文件；markme 一侧改了口径而夹具没变，本测试立刻红。

等价命题：三种情形（完整 1,400 行 / 最短可用 1,312 行 / 差一行的 1,311 行）上，
分位数与 σ 逐项相对误差 ≤ 1e-9，触及概率逐项绝对误差 ≤ 1e-9，状态逐期限相同。

``spec_hash`` **不在这里重算**（§3.2）：它是 low-buy 在导出时对存下的数字算的，
标识「这份夹具」；两个实现相差 1e-13 就可能让某个取整后的数字翻转。
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from pipeline.distribution import model as M

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "close_anchor"
RTOL = 1e-9
#: 接近 0 的分位数用相对容差会误报，加一个绝对下限（§8）。
ATOL_Q = 1e-12
ATOL_P = 1e-9


def _expected() -> dict[str, Any]:
    out: dict[str, Any] = json.loads((FIXTURE / "expected.json").read_text(encoding="utf-8"))
    return out


def _input() -> pd.DataFrame:
    raw = pd.read_csv(FIXTURE / "input.csv")
    return raw.rename(
        columns={"O": "open", "H": "high", "L": "low", "C": "close", "AdjClose": "adj_close"}
    )


def test_fixture_provenance() -> None:
    e = _expected()
    assert re.fullmatch(r"[0-9a-f]{40}", e["source_commit"])
    assert re.fullmatch(r"[0-9a-f]{64}", e["spec_hash"])
    assert set(e["cases"]) == {"full", "shortest", "one_short"}


def test_spec_constants_match_fixture() -> None:
    """markme 的模型常数与夹具记录的规格逐项一致 —— 参数漂移不必等数值去暴露。"""
    spec = _expected()["spec"]
    assert spec["anchor"] == "close"
    assert spec["fit_w"] == M.FIT_W
    assert spec["z_w"] == M.Z_W
    assert spec["v_floor"] == M.V_FLOOR
    assert spec["rv_floor"] == M.RV_FLOOR
    assert spec["horizons"] == [M.HORIZONS[0], M.HORIZONS[-1]]
    assert spec["taus"] == [float(t) for t in M.TAUS]
    assert spec["store_levels"] == list(M.STORE_LEVELS)
    # 阈值是 ln(1.05) 一类的浮点数：不同平台的 libm 末位可以差 1 ulp（CI 换了 Python 构建后实测），
    # 名字与方向逐项相等，数值按相对 1e-15 比。
    got = [[n, s, x] for n, s, x, _ in M.TOUCH]
    assert [[n, s] for n, s, _ in got] == [[n, s] for n, s, _ in spec["touch"]]
    for (_, _, x), (_, _, y) in zip(got, spec["touch"], strict=True):
        assert math.isclose(float(x), float(y), rel_tol=1e-15), (x, y)  # type: ignore[arg-type]
    assert spec["har_lags"] == [1, 5, 22]
    # M20：去漂移（low-buy T-029）。
    assert spec["formula_version"] == M.FORMULA_VERSION
    assert spec["drift"] == M.DRIFT


def test_path_extremes_detrended_along_path() -> None:
    """路径极值在第 k 步减去 k·μ_j（不是整段平移），用朴素循环对照。"""
    p = M.prepare(_input())
    rows = np.array([100, 500, 900])
    mu = np.array([0.001, -0.002, 0.0005])
    h = 7
    up, dn = M.detrended_extremes(p, h, rows, mu)
    for i, (j, u) in enumerate(zip(rows, mu, strict=True)):
        hi = [math.log(p.hs[j + k] / p.cs[j]) - k * u for k in range(1, h + 1)]
        lo = [math.log(p.ls[j + k] / p.cs[j]) - k * u for k in range(1, h + 1)]
        assert math.isclose(up[i], max(hi), rel_tol=0, abs_tol=1e-12)
        assert math.isclose(dn[i], min(lo), rel_tol=0, abs_tol=1e-12)


@pytest.mark.parametrize("case", ["full", "shortest", "one_short"])
def test_equivalent_to_reference(case: str) -> None:
    exp = _expected()["cases"][case]
    df = _input().iloc[: exp["rows"]].reset_index(drop=True)
    got = M.forecast_all(df)
    for h, fc in got.items():
        e = exp["horizons"][str(h)]
        assert fc.status == e["status"], (case, h)
        if fc.status != "ok":
            continue
        assert fc.sigma is not None and fc.q99 is not None and fc.touch is not None
        assert np.isclose(fc.sigma, e["sigma"], rtol=RTOL, atol=ATOL_Q), (case, h)
        for k in ("y", "U", "D"):
            assert np.allclose(fc.q99[k], e["q99"][k], rtol=RTOL, atol=ATOL_Q), (case, h, k)
            assert np.allclose(fc.stored_quantiles(k), e["q"][k], rtol=RTOL, atol=ATOL_Q), (
                case,
                h,
                k,
            )
        for name, *_ in M.TOUCH:
            assert abs(fc.touch[name] - e[f"p_touch_{name}"]) <= ATOL_P, (case, h, name)


def test_min_bars_matches_reference() -> None:
    """``MIN_BARS``（前端「需 N 根」的文案）与夹具的最短可用历史一致。"""
    assert _expected()["cases"]["shortest"]["rows"] == M.MIN_BARS
