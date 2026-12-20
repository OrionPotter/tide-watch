from datetime import date
from unittest.mock import Mock
import pytest
from services import ths_market as market
from services.portfolio_service import PortfolioService


def test_quote(monkeypatch):
    response = Mock(text='quotebridge_v6_line_hs_600000_00_today({"hs_600000":{"11":"10.41","1":"'+date.today().strftime("%Y%m%d")+'"}})')
    monkeypatch.setattr(market.requests, "get", lambda *a, **k: response)
    assert PortfolioService.get_real_time_price("sh600000") == ("sh600000",10.41,None,None)
    response.text = "<html></html>"
    with pytest.raises(ValueError):
        market.quote("600000")


def test_history(monkeypatch):
    def fetch(code, kind, part):
        assert kind == "01"
        return {"year":{"2025":1,"2026":1},"data":("20251231" if part=="2025" else "20260105")+",9,11,8,10,500,5000,1"}
    monkeypatch.setattr(market,"fetch",fetch)
    df = market.history("000001","20251231","20260105")
    assert df.date.dt.strftime("%Y%m%d").tolist()==["20251231","20260105"]
    assert list(df.iloc[0,1:])==[9,11,8,10,5,5000,1]


def test_fallback(monkeypatch):
    monkeypatch.setattr(market,"fetch",Mock(side_effect=ValueError))
    tx = Mock(return_value="fallback")
    monkeypatch.setattr(market.ak,"stock_zh_a_hist_tx",tx)
    assert market.history("920001","20260101","20260102")=="fallback"
    assert tx.call_args.kwargs["symbol"]=="bj920001"
