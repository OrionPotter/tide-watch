from datetime import date
import pytest
from services.dividends import parse_bonus


def parse(rows):
    body = "".join("<tr>"+"".join(f"<td>{v}</td>" for v in row)+"</tr>" for row in rows)
    return parse_bonus("<table><tr><th>A股除权除息日</th><th>方案进度</th><th>分红方案说明</th></tr>"+body+"</table>",date(2026,12,20))


def test_trailing_dividends():
    assert parse([("2025-12-20","实施方案","10派9元"),
                  ("2026-03-01","实施方案","10派4.2元(含税)"),
                  ("2026-12-20","实施方案","10派1元"),
                  ("2026-12-21","实施方案","10派2元"),
                  ("--","董事会预案","10派5元")]) == .52


def test_zero_and_missing():
    assert parse([("--","董事会预案","不分配不转增")]) == 0
    with pytest.raises(ValueError):
        parse([])
    with pytest.raises(ValueError):
        parse([("2026-12-20","实施方案","10派未知元")])
