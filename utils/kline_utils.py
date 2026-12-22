from __future__ import annotations

import pandas as pd

_PERIOD_DAYS = {'2d': 2, '3d': 3}
_DEFAULT_COLUMNS = {
    'date': '日期',
    'open': '开盘',
    'close': '收盘',
    'high': '最高',
    'low': '最低',
    'volume': 'volume',
    'amount': 'amount',
}


def resample_kline(df: pd.DataFrame | None, period: str, columns: dict[str, str] | None = None) -> pd.DataFrame | None:
    """Aggregate daily bars into N-trading-day bars (2d/3d)."""
    if df is None or df.empty:
        return df
    size = _PERIOD_DAYS.get(str(period).lower())
    if not size:
        return df

    cols = dict(_DEFAULT_COLUMNS)
    if columns:
        cols.update(columns)

    date_col = cols['date']
    if date_col not in df.columns:
        return df

    work = df.copy()
    work['_tw_dt'] = pd.to_datetime(work[date_col], errors='coerce')
    work = work.dropna(subset=['_tw_dt']).sort_values('_tw_dt').reset_index(drop=True)
    if work.empty:
        return work.drop(columns=['_tw_dt'])
    work['_tw_group'] = work.index // size

    grouped = work.groupby('_tw_group', sort=True)
    agg = {
        cols['open']: 'first',
        cols['close']: 'last',
        cols['high']: 'max',
        cols['low']: 'min',
    }
    if cols['volume'] in work.columns:
        agg[cols['volume']] = 'sum'
    if cols['amount'] in work.columns:
        agg[cols['amount']] = 'sum'

    out = grouped.agg(agg)
    out[date_col] = grouped[date_col].last()
    ordered = [column for column in df.columns if column in out.columns]
    out = out[ordered].reset_index(drop=True)
    return out
