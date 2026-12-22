from __future__ import annotations

from typing import Any

from services.portfolio_service import PortfolioService


class DashboardService:
    @staticmethod
    def build_payload(
        monitor_stocks: list[dict[str, Any]],
        portfolio_rows: list[dict[str, Any]],
        portfolio_summary: dict[str, Any],
    ) -> dict[str, Any]:
        focus_stocks = sorted(
            monitor_stocks,
            key=lambda item: (
                bool(item.get('is_focus')),
                item.get('score', 0),
                bool(item.get('is_holding', False)),
            ),
            reverse=True,
        )[:6]
        buy_candidates = sorted(
            [stock for stock in monitor_stocks if stock.get('is_buy_candidate')],
            key=lambda item: (item.get('score', 0), item.get('current_price', 0)),
            reverse=True,
        )[:8]
        risk_stocks = sorted(
            [stock for stock in monitor_stocks if stock.get('is_risk_stock')],
            key=lambda item: (item.get('risk_level') == 'high', item.get('is_holding', False), item.get('score', 0)),
            reverse=True,
        )[:8]

        return {
            'portfolio_summary': portfolio_summary,
            'portfolio_rows': portfolio_rows[:8],
            'focus_stocks': focus_stocks,
            'buy_candidates': buy_candidates,
            'risk_stocks': risk_stocks,
            'system_status': {
                'holding_count': len(portfolio_rows),
                'monitor_count': len(monitor_stocks),
                'focus_count': len(focus_stocks),
            },
        }

    @staticmethod
    async def get_dashboard_data(monitor_stocks: list[dict[str, Any]], refresh: bool = False) -> dict[str, Any]:
        portfolio_rows, portfolio_summary = await PortfolioService.get_portfolio_data(refresh=refresh)
        return DashboardService.build_payload(monitor_stocks, portfolio_rows, portfolio_summary)
