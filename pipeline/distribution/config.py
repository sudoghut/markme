"""``config/distribution.yaml`` 的模型（docs/add-return-distribution.md §8）。

单独成文件，不并进 :class:`pipeline.config.Config`：分布管道与价格管道互不依赖，
价格管道的 ``load_config`` 不该因为这份可选板块的配置有误而整个起不来（同 ``macro/config.py``）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import yaml
from pydantic import Field, model_validator

from pipeline.config import CONFIG_DIR, _Strict
from pipeline.distribution.model import HORIZONS, MIN_BARS
from pipeline.errors import ConfigError

__all__ = ["DistributionConfig", "load_distribution_config"]

PosInt = Annotated[int, Field(ge=1)]


class DistributionConfig(_Strict):
    enabled: bool
    lookback_bars: PosInt
    table_horizon: PosInt
    spec_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    close_rtol: Annotated[float, Field(gt=0, lt=1e-3)]
    request_interval_seconds: Annotated[float, Field(ge=0)]
    max_requests_per_run: PosInt
    retry_max_attempts: PosInt
    #: 历史比窗口短、允许按 insufficient_history 处理的标的（§2.4 规则 4）。现为空。
    short_history: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> DistributionConfig:
        if self.lookback_bars < MIN_BARS:
            raise ConfigError(
                f"distribution.yaml 的 lookback_bars({self.lookback_bars}) < 模型的最短可用历史"
                f"({MIN_BARS})：每个标的都会是 insufficient_history，整块永远是空的。"
            )
        if self.table_horizon not in HORIZONS:
            raise ConfigError(
                f"table_horizon({self.table_horizon}) 不在模型的期限范围 "
                f"{HORIZONS[0]}..{HORIZONS[-1]} 里"
            )
        return self


def load_distribution_config(config_dir: Path | None = None) -> DistributionConfig:
    path = (config_dir or CONFIG_DIR) / "distribution.yaml"
    raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} 不是一个映射")
    return DistributionConfig.model_validate(raw)
