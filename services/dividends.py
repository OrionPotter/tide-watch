"""按除息日累计近十二个月税前现金股息。"""
import calendar
from datetime import date
from decimal import Decimal
from functools import lru_cache
import math
import os
import re
import threading
import time

from bs4 import BeautifulSoup
import requests

from services.ths_market import code_of
from utils.logger import get_logger

logger = get_logger('dividends')
_failure_until: dict[str, float] = {}
_failure_lock = threading.Lock()


def parse_bonus(html, today):
    table = BeautifulSoup(html, "html.parser").find("table")
    if not table:
        raise ValueError("无分红表")
    rows = table.find_all("tr")
    headers = [cell.get_text(strip=True) for cell in rows[0].find_all(["th","td"])]
    indices = [headers.index(k) for k in ("A股除权除息日","方案进度","分红方案说明")]
    cutoff = today.replace(year=today.year-1, day=min(today.day, calendar.monthrange(today.year-1,today.month)[1]))
    total = Decimal(0)
    valid = False
    for row in rows[1:]:
        cells = [cell.get_text(strip=True) for cell in row.find_all("td")]
        if not cells:
            continue
        day, status, plan = (cells[i] for i in indices)
        if not plan or not status:
            raise ValueError("分红行不完整")
        valid = True
        if status != "实施方案" or "派" not in plan:
            continue
        if day in ("--", "") and "实施公告日" in headers:
            notice = cells[headers.index("实施公告日")]
            if notice not in ("--", "") and date.fromisoformat(notice).year < cutoff.year:
                continue
            if re.match(r"^\d{4}", cells[0]) and int(cells[0][:4]) < cutoff.year - 1:
                continue
        if not cutoff < date.fromisoformat(day) <= today:
            continue
        match = re.search(r"^(\d+(?:\.\d+)?).*?派(?:现)?(\d+(?:\.\d+)?)元", re.sub(r"\s+", "", plan))
        if not match:
            raise ValueError("分红金额无法解析")
        total += Decimal(match[2]) / Decimal(match[1])
    if not valid:
        raise ValueError("缺少分红记录")
    return float(total)


@lru_cache(maxsize=1024)
def _lookup(code, today, interval):
    response = requests.get(f"https://basic.10jqka.com.cn/new/{code}/bonus.html",
                            headers={"User-Agent":"Mozilla/5.0"}, timeout=6)
    response.raise_for_status()
    return parse_bonus(response.content.decode("gbk", "replace"), today)


def clear_caches():
    _lookup.cache_clear()
    with _failure_lock:
        _failure_until.clear()


def _failure_ttl() -> float:
    raw = os.getenv('DIVIDEND_FAILURE_TTL_SECONDS', '').strip()
    if not raw:
        return 3600.0
    try:
        value = float(raw)
    except ValueError:
        return 3600.0
    return value if math.isfinite(value) and value > 0 else 3600.0


def dividend_ttm(symbol):
    code = code_of(symbol)
    now = time.monotonic()
    with _failure_lock:
        if now < _failure_until.get(code, 0):
            return None
    try:
        value = _lookup(code, date.today(), int(now // 3600))
    except Exception as exc:
        with _failure_lock:
            _failure_until[code] = now + _failure_ttl()
        logger.warning("获取 %s 分红明细失败: %s", code, exc)
        return None
    with _failure_lock:
        _failure_until.pop(code, None)
    return value
