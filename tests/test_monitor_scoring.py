from pathlib import Path

import pytest

from services.monitor_scoring_service import MonitorScoringService

ROOT = Path(__file__).resolve().parents[1]


def _score(holding=False, **overrides):
    stock = {
        'code': 'sh600000',
        'name': 'Test',
        'current_price': 10.0,
        'valuation_status': '正常',
        'technical_status': '无信号',
        'trend': '多头',
        'reasonable_price_min': None,
        'reasonable_price_max': None,
    }
    stock.update(overrides)
    holding_codes = {stock['code']} if holding else set()
    return MonitorScoringService.score_stock(stock, holding_codes)


@pytest.mark.parametrize(
    ('overrides', 'holding', 'expected_action', 'expected_buy', 'expected_risk'),
    [
        ({'valuation_status': '低估', 'technical_status': '加仓', 'trend': '多头'}, False, '分批买入', True, False),
        ({'valuation_status': '低估', 'technical_status': '加仓', 'trend': '震荡'}, True, '分批买入', True, False),
        ({'valuation_status': '低估', 'technical_status': '加仓', 'trend': '空头'}, False, '观望', False, True),
        ({'valuation_status': '低估', 'technical_status': '无信号', 'trend': '震荡'}, False, '关注', True, False),
        ({'valuation_status': '正常', 'technical_status': '无信号', 'trend': '多头'}, False, '关注', True, False),
        ({'valuation_status': '正常', 'technical_status': '无信号', 'trend': '多头'}, True, '持有', False, False),
        ({'valuation_status': '低估', 'technical_status': '无信号', 'trend': '震荡'}, True, '持有', False, False),
        ({'valuation_status': '高估', 'technical_status': '无信号', 'trend': '多头'}, False, '观望', False, True),
        ({'valuation_status': '高估', 'technical_status': '无信号', 'trend': '多头'}, True, '观望', False, True),
        ({'valuation_status': '正常', 'technical_status': '无信号', 'trend': '空头'}, True, '观望', False, True),
        ({'valuation_status': '低估', 'technical_status': '破位', 'trend': '多头'}, False, '回避', False, True),
        ({'valuation_status': '高估', 'technical_status': '无信号', 'trend': '空头'}, True, '回避', False, True),
    ],
)
def test_action_mapping(overrides, holding, expected_action, expected_buy, expected_risk):
    result = _score(holding=holding, **overrides)

    assert result['action_label'] == expected_action
    assert result['is_buy_candidate'] is expected_buy
    assert result['is_risk_stock'] is expected_risk


def test_templates_use_unified_action_labels():
    monitor_html = (ROOT / 'templates' / 'monitor.html').read_text(encoding='utf-8')
    index_html = (ROOT / 'templates' / 'index.html').read_text(encoding='utf-8')
    styles_css = (ROOT / 'static' / 'styles.css').read_text(encoding='utf-8')

    for html in (monitor_html, index_html):
        for label in ('分批买入', '关注', '持有', '观望', '回避'):
            assert f"'{label}'" in html
        for obsolete in ('可分批', '接近买点', '高估谨慎'):
            assert obsolete not in html
        assert 'badge-cyan-soft' in html

    assert 'data-filter="buy">买入机会</button>' in monitor_html
    assert 'item.is_buy_candidate' in monitor_html
    assert 'item.is_risk_stock' in monitor_html
    assert 'function technicalBadge(label)' in monitor_html
    assert "if (label === '加仓') return badge(label, 'badge-success-soft');" in monitor_html
    assert "if (label === '破位') return badge(label, 'badge-danger-soft');" in monitor_html
    assert 'technicalBadge(item.technical_status)' in monitor_html
    assert '.badge-cyan-soft' in styles_css
