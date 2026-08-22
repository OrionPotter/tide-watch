from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from typing import Any
from utils.paths import TEMPLATES_DIR

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def render_page(template_name: str, request: Request, **context: Any) -> HTMLResponse:
    return templates.TemplateResponse(template_name, {'request': request, **context})
