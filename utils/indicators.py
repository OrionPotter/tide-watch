from __future__ import annotations

import math


def ema_series(values, period: int) -> list[float]:
    if period <= 0:
        raise ValueError('EMA period must be positive')
    if not values:
        return []
    multiplier = 2.0 / (period + 1)
    result = []
    current = None
    for raw in values:
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError('EMA input must be finite')
        if current is None:
            current = value
        else:
            current = value * multiplier + current * (1 - multiplier)
        result.append(current)
    return result


def sma_series(values, period: int) -> list[float | None]:
    if period <= 0:
        raise ValueError('SMA period must be positive')
    result: list[float | None] = [None] * len(values)
    total = 0.0
    for index, raw in enumerate(values):
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError('SMA input must be finite')
        total += value
        if index >= period:
            total -= float(values[index - period])
        if index >= period - 1:
            result[index] = total / period
    return result


def macd_series(closes, fast: int = 12, slow: int = 26, signal: int = 9):
    fast_ema = ema_series(closes, fast)
    slow_ema = ema_series(closes, slow)
    dif = [fast_value - slow_value for fast_value, slow_value in zip(fast_ema, slow_ema)]
    dea = ema_series(dif, signal)
    hist = [(dif_value - dea_value) * 2 for dif_value, dea_value in zip(dif, dea)]
    return dif, dea, hist
