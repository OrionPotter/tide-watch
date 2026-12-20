"""同花顺网页行情。仅解析 JSONP 数据，不执行脚本。"""
import json
import logging
import math
import re
from datetime import date, datetime

import akshare as ak
import pandas as pd
import requests

logger = logging.getLogger(__name__)
PERIOD = {"daily": "01", "weekly": "11", "monthly": "21"}


def code_of(symbol):
    match = re.fullmatch(r"(?:sh|sz|bj)?([0-9]{6})", symbol.lower())
    if not match:
        raise ValueError("无效股票代码")
    return match[1]


def fetch(symbol, kind, part):
    code = code_of(symbol)
    url = f"https://d.10jqka.com.cn/v6/line/hs_{code}/{kind}/{part}.js"
    response = requests.get(url, headers={"Referer": "https://q.10jqka.com.cn/",
                                         "User-Agent": "Mozilla/5.0"}, timeout=6)
    response.raise_for_status()
    prefix = f"quotebridge_v6_line_hs_{code}_{kind}_{part}("
    text = response.text.strip().rstrip(";")
    if not text.startswith(prefix) or not text.endswith(")"):
        raise ValueError("同花顺响应格式或代码不匹配")
    return json.loads(text[len(prefix):-1])


def quote(symbol):
    item = fetch(symbol, "00", "today")["hs_" + code_of(symbol)]
    day = datetime.strptime(item["1"], "%Y%m%d").date()
    price = float(item["11"])
    if not math.isfinite(price) or price <= 0 or not 0 <= (date.today()-day).days <= 5:
        raise ValueError("报价无效或已过期")
    return price, item.get("name") or code_of(symbol)


def bars(payload):
    rows = []
    for line in payload["data"].strip(";").split(";"):
        fields = line.split(",")
        day = datetime.strptime(fields[0], "%Y%m%d")
        op, high, low, close, shares, amount = map(float, fields[1:7])
        if not all(map(math.isfinite, (op, high, low, close, shares, amount))) or not (
                low <= min(op, close) <= max(op, close) <= high and shares >= 0 and amount >= 0):
            raise ValueError("同花顺 K 线字段异常")
        rows.append((day, op, high, low, close, shares/100, amount,
                     float(fields[7] or 0) if len(fields)>7 else 0))
    return pd.DataFrame(rows, columns=["date","open","high","low","close","volume","amount","turnover"])


def history(symbol, start_date, end_date):
    start = datetime.strptime(start_date, "%Y%m%d")
    end = datetime.strptime(end_date, "%Y%m%d")
    try:
        latest = fetch(symbol, "01", "last")
        df = bars(latest)
        if start < df.date.min():
            years = sorted(int(y) for y in latest["year"] if start.year <= int(y) <= min(end.year,df.date.min().year))
            parts = []
            for year in years:
                part = bars(fetch(symbol, "01", str(year)))
                if not (part.date.dt.year == year).all():
                    raise ValueError("年度数据不匹配")
                parts.append(part)
            df = pd.concat([*parts, df], ignore_index=True).drop_duplicates("date",keep="last")
        return df[df.date.between(start,end)].sort_values("date").reset_index(drop=True)
    except Exception as exc:
        logger.warning("同花顺日线 %s 不可用，回退腾讯 (%s)", symbol, type(exc).__name__)
        code = code_of(symbol)
        prefix = "sh" if code.startswith(("5","6")) else "bj" if code.startswith(("4","8","92")) else "sz"
        return ak.stock_zh_a_hist_tx(symbol=prefix+code,start_date=start_date,end_date=end_date,adjust="qfq")


def analysis(symbol, period, count):
    df = bars(fetch(symbol, PERIOD[period], "last")).sort_values("date")
    if period == "daily" and len(df) < count:
        years = max(1, (count+199)//200)
        df = history(symbol, f"{max(1990,date.today().year-years)}0101", date.today().strftime("%Y%m%d"))
    if df.empty or "volume" not in df:
        raise ValueError("缺少分析数据")
    prev = df.close.shift().replace(0, float("nan"))
    df["change_pct"] = ((df.close-prev)/prev*100).fillna(0)
    df["amplitude"] = ((df.high-df.low)/prev*100).fillna(0)
    return df
