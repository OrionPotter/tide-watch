import math
from typing import Annotated, Literal

from pydantic import Field

from utils.stock_code import normalize_stock_code

Timeframe = Literal['1d', '2d', '3d']
AnalysisPeriod = Literal['daily', 'weekly', 'monthly']

PositivePrice = Annotated[float, Field(gt=0, allow_inf_nan=False)]
PositiveShares = Annotated[int, Field(gt=0, le=10**12)]
PositivePE = Annotated[float, Field(gt=0, le=10000, allow_inf_nan=False)]


def normalize_code(value: str) -> str:
    return normalize_stock_code(value.strip())


def validate_name(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError('名称不能为空')
    if len(cleaned) > 100:
        raise ValueError('名称不能超过 100 个字符')
    return cleaned


def validate_finite_positive(value: float, field_name: str) -> float:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f'{field_name}必须为大于 0 的有限数值')
    return value
