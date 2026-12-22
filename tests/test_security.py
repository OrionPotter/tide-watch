from base64 import b64encode
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from utils.security import (
    SecurityMiddleware,
    enforce_request_security,
    get_cors_origins,
    is_loopback_client,
    verify_basic_auth,
)


def _request(path='/api/ping', method='GET', client_host='127.0.0.1', headers=None):
    return SimpleNamespace(
        url=SimpleNamespace(path=path),
        method=method,
        client=SimpleNamespace(host=client_host),
        headers=Headers(headers or {}),
    )


class _ClientHostMiddleware:
    def __init__(self, app, host='127.0.0.1'):
        self.app = app
        self.host = host

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http':
            scope = dict(scope)
            scope['client'] = (self.host, 50000)
        await self.app(scope, receive, send)


def _make_client(host='127.0.0.1'):
    app = FastAPI()
    app.add_middleware(SecurityMiddleware)
    app.add_middleware(_ClientHostMiddleware, host=host)

    @app.get('/api/ping')
    async def ping():
        return {'ok': True}

    @app.post('/api/echo')
    async def echo():
        return {'ok': True}

    return TestClient(app)


def test_security_headers_and_same_origin(monkeypatch):
    monkeypatch.delenv('TIDEWATCH_AUTH_USERNAME', raising=False)
    monkeypatch.delenv('TIDEWATCH_AUTH_PASSWORD', raising=False)
    monkeypatch.delenv('CORS_ORIGINS', raising=False)
    client = _make_client()

    safe_response = client.get('/api/ping')
    assert safe_response.status_code == 200
    assert safe_response.headers['x-content-type-options'] == 'nosniff'
    assert safe_response.headers['x-frame-options'] == 'DENY'
    assert safe_response.headers['referrer-policy'] == 'same-origin'

    blocked = client.post('/api/echo', headers={'Origin': 'http://evil.example'})
    assert blocked.status_code == 403

    same_origin = client.post('/api/echo', headers={'Origin': 'http://testserver'})
    assert same_origin.status_code == 200

    cross_site = client.post('/api/echo', headers={'Sec-Fetch-Site': 'cross-site'})
    assert cross_site.status_code == 403


def test_basic_auth_required_when_configured(monkeypatch):
    monkeypatch.setenv('TIDEWATCH_AUTH_USERNAME', 'alice')
    monkeypatch.setenv('TIDEWATCH_AUTH_PASSWORD', 'secret')
    client = _make_client()

    missing = client.get('/api/ping')
    assert missing.status_code == 401
    assert missing.headers['www-authenticate'].startswith('Basic')
    assert missing.headers['x-content-type-options'] == 'nosniff'

    wrong = client.get('/api/ping', auth=('alice', 'wrong'))
    assert wrong.status_code == 401

    good = client.get('/api/ping', auth=('alice', 'secret'))
    assert good.status_code == 200


def test_partial_auth_configuration_is_disabled(monkeypatch):
    monkeypatch.setenv('TIDEWATCH_AUTH_USERNAME', 'alice')
    monkeypatch.delenv('TIDEWATCH_AUTH_PASSWORD', raising=False)
    monkeypatch.delenv('CORS_ORIGINS', raising=False)

    assert verify_basic_auth(None) is False
    assert enforce_request_security(_request(client_host='127.0.0.1')) is None


def test_verify_basic_auth_rejects_malformed_headers(monkeypatch):
    monkeypatch.setenv('TIDEWATCH_AUTH_USERNAME', 'alice')
    monkeypatch.setenv('TIDEWATCH_AUTH_PASSWORD', 'secret')

    assert verify_basic_auth('Bearer token') is False
    assert verify_basic_auth('Basic !!!') is False
    assert verify_basic_auth('Basic ' + b64encode(b'alice').decode()) is False
    valid = b64encode(b'alice:secret').decode()
    assert verify_basic_auth(f'Basic {valid}') is True


def test_non_loopback_client_blocked_without_auth(monkeypatch):
    monkeypatch.delenv('TIDEWATCH_AUTH_USERNAME', raising=False)
    monkeypatch.delenv('TIDEWATCH_AUTH_PASSWORD', raising=False)
    monkeypatch.delenv('CORS_ORIGINS', raising=False)

    assert is_loopback_client('127.0.0.1')
    assert is_loopback_client('::1')
    blocked = enforce_request_security(_request(client_host='192.168.1.20'))
    assert blocked is not None
    assert blocked.status_code == 403
    assert blocked.headers['x-frame-options'] == 'DENY'


def test_cors_origins_default_empty_and_parsed(monkeypatch):
    monkeypatch.delenv('CORS_ORIGINS', raising=False)
    assert get_cors_origins() == []

    monkeypatch.setenv('CORS_ORIGINS', 'http://localhost:5173/, https://app.example ')
    assert get_cors_origins() == ['http://localhost:5173', 'https://app.example']

    monkeypatch.delenv('TIDEWATCH_AUTH_USERNAME', raising=False)
    monkeypatch.delenv('TIDEWATCH_AUTH_PASSWORD', raising=False)
    allowed = enforce_request_security(
        _request(
            path='/api/echo',
            method='POST',
            client_host='127.0.0.1',
            headers={'Origin': 'https://app.example'},
        )
    )
    assert allowed is None
