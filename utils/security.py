from __future__ import annotations

import hmac
import logging
import os
from base64 import b64decode
from urllib.parse import urlsplit

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, PlainTextResponse, Response

logger = logging.getLogger(__name__)

SAFE_METHODS = {'GET', 'HEAD', 'OPTIONS', 'TRACE'}
LOOPBACK_HOSTS = {'localhost', '127.0.0.1', '::1', 'testclient'}


def is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    normalized = host.strip().lower().strip('[]')
    return (
        normalized in LOOPBACK_HOSTS
        or normalized.startswith('127.')
        or normalized == '::ffff:127.0.0.1'
    )


def is_loopback_client(host: str | None) -> bool:
    return is_loopback_host(host)


def get_auth_credentials() -> tuple[str, str] | None:
    username = os.getenv('TIDEWATCH_AUTH_USERNAME', '')
    password = os.getenv('TIDEWATCH_AUTH_PASSWORD', '')
    if username and password:
        return username, password
    return None


def auth_enabled() -> bool:
    return get_auth_credentials() is not None


def get_cors_origins() -> list[str]:
    return [
        origin.strip().rstrip('/')
        for origin in os.getenv('CORS_ORIGINS', '').split(',')
        if origin.strip()
    ]


def verify_basic_auth(authorization: str | None) -> bool:
    credentials = get_auth_credentials()
    if not credentials or not authorization:
        return False
    scheme, _, encoded = authorization.partition(' ')
    if scheme.lower() != 'basic' or not encoded:
        return False
    try:
        decoded = b64decode(encoded.strip(), validate=True).decode('utf-8')
    except Exception:
        return False
    username, separator, password = decoded.partition(':')
    if not separator:
        return False
    expected_username, expected_password = credentials
    return hmac.compare_digest(username, expected_username) and hmac.compare_digest(
        password, expected_password
    )


def _origin_matches_host(origin: str, host_header: str) -> bool:
    candidate = origin.strip().rstrip('/')
    if not candidate:
        return False
    allowed_origins = {item.lower() for item in get_cors_origins()}
    if candidate.lower() in allowed_origins:
        return True
    try:
        parsed = urlsplit(candidate)
        if parsed.scheme not in {'http', 'https'} or not parsed.hostname:
            return False
        origin_port = parsed.port or (443 if parsed.scheme == 'https' else 80)
        host_part = urlsplit(f'//{host_header}')
        if not host_part.hostname:
            return False
        host_port = host_part.port or (443 if parsed.scheme == 'https' else 80)
    except ValueError:
        return False
    return parsed.hostname.lower() == host_part.hostname.lower() and origin_port == host_port


def is_same_origin_request(request) -> bool:
    fetch_site = request.headers.get('sec-fetch-site', '').lower()
    if fetch_site == 'cross-site':
        return False
    host_header = request.headers.get('host', '')
    origin = request.headers.get('origin')
    if origin:
        return _origin_matches_host(origin, host_header)
    referer = request.headers.get('referer')
    if referer:
        return _origin_matches_host(referer, host_header)
    return True


def apply_security_headers(response: Response) -> Response:
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'DENY')
    response.headers.setdefault('Referrer-Policy', 'same-origin')
    response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
    return response


def enforce_request_security(request) -> Response | None:
    path = request.url.path
    client_host = request.client.host if request.client else ''
    credentials = get_auth_credentials()

    if credentials:
        if not verify_basic_auth(request.headers.get('authorization')):
            headers = {'WWW-Authenticate': 'Basic realm="Tidewatch", charset="UTF-8"'}
            if path.startswith('/api/'):
                response = JSONResponse({'detail': '需要身份验证'}, status_code=401, headers=headers)
            else:
                response = PlainTextResponse('需要身份验证', status_code=401, headers=headers)
            return apply_security_headers(response)
    elif not is_loopback_client(client_host):
        logger.warning('拒绝来自非本机地址 %s 的访问：未配置 TIDEWATCH_AUTH_USERNAME / TIDEWATCH_AUTH_PASSWORD', client_host)
        if path.startswith('/api/'):
            response = JSONResponse({'detail': '未配置访问认证，仅允许本机访问'}, status_code=403)
        else:
            response = PlainTextResponse('未配置访问认证，仅允许本机访问', status_code=403)
        return apply_security_headers(response)

    if request.method.upper() not in SAFE_METHODS and not is_same_origin_request(request):
        return apply_security_headers(JSONResponse({'detail': '请求来源校验失败'}, status_code=403))

    return None


class SecurityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        blocked = enforce_request_security(request)
        if blocked is not None:
            return blocked
        response = await call_next(request)
        return apply_security_headers(response)
