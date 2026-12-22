import math

import pytest

from utils.indicators import ema_series, macd_series, sma_series


def test_ema_series_uses_first_value_as_seed():
    values = [10.0, 11.0, 12.0, 13.0]
    result = ema_series(values, 3)
    multiplier = 2.0 / 4
    expected = [10.0]
    for value in values[1:]:
        expected.append(value * multiplier + expected[-1] * (1 - multiplier))
    assert result == pytest.approx(expected)
    assert len(result) == len(values)


def test_ema_series_validates_inputs():
    assert ema_series([], 8) == []
    with pytest.raises(ValueError):
        ema_series([1.0, 2.0], 0)
    with pytest.raises(ValueError):
        ema_series([1.0, math.nan], 8)


def test_sma_series_returns_none_until_window_filled():
    result = sma_series([1, 2, 3, 4, 5], 3)
    assert result == [None, None, 2.0, 3.0, 4.0]
    with pytest.raises(ValueError):
        sma_series([1, 2], 0)
    with pytest.raises(ValueError):
        sma_series([1, math.inf], 2)


def test_macd_series_uses_chinese_histogram_convention():
    closes = [10 + i * 0.2 for i in range(60)]
    dif, dea, hist = macd_series(closes)
    assert len(dif) == len(dea) == len(hist) == len(closes)
    assert dif[-1] > 0
    assert hist == pytest.approx([(d - e) * 2 for d, e in zip(dif, dea)])
