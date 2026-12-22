from fastapi import FastAPI

from api.admin_routes import admin_router
from api.dashboard_routes import dashboard_router
from api.analysis_routes import analysis_router
from api.learn_routes import learn_router
from api.monitor_routes import monitor_router
from api.portfolio_routes import portfolio_router
from api.recap_routes import recap_router
from api.screener_routes import screener_router
from api.stock_list_routes import stock_list_router
from api.t_trade_routes import t_trade_router
from api.tools_routes import tools_router

ROUTERS = (
    (dashboard_router, '/api/dashboard', 'dashboard'),
    (analysis_router, '/api/analysis', 'analysis'),
    (recap_router, '/api/recaps', 'recaps'),
    (learn_router, '/api/learn', 'learn'),
    (portfolio_router, '/api/portfolio', 'portfolio'),
    (monitor_router, '/api/monitor', 'monitor'),
    (admin_router, '/api/admin', 'admin'),
    (tools_router, '/api/tools', 'tools'),
    (stock_list_router, '/api/stock-list', 'stock-list'),
    (t_trade_router, '/api/t-trade', 't-trade'),
    (screener_router, '/api/screener', 'screener'),
)


def register_api_routers(app: FastAPI) -> None:
    for router, prefix, tag in ROUTERS:
        app.include_router(router, prefix=prefix, tags=[tag])
