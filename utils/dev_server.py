"""Local reload supervisor. A pipe also works without a Windows console."""
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import uvicorn

from utils.logger import get_logger

logger = get_logger('dev_server')

ROOT = Path(__file__).resolve().parents[1]


def sources():
    files = {}
    for folder, dirs, names in os.walk(ROOT):
        dirs[:] = [d for d in dirs if not d.startswith('.') and d not in {
            'logs', 'static', 'node_modules', '__pycache__', 'venv'
        }]
        for name in names:
            if name.endswith('.py'):
                path = Path(folder) / name
                try:
                    files[path] = path.stat().st_mtime_ns
                except FileNotFoundError:
                    pass
    return files


def serve(app, port, host='127.0.0.1'):
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port))

    def stop_on_eof():
        # The supervisor closes this pipe on reload or exit.
        os.read(0, 1)
        server.should_exit = True

    threading.Thread(target=stop_on_eof, daemon=True).start()
    server.run()


def resolve_host():
    from utils.security import auth_enabled, is_loopback_host

    host = os.getenv('TIDEWATCH_HOST', '127.0.0.1').strip() or '127.0.0.1'
    if not is_loopback_host(host) and not auth_enabled():
        raise SystemExit(
            '拒绝在未配置身份验证的情况下监听非本机地址。'
            '请设置 TIDEWATCH_AUTH_USERNAME 和 TIDEWATCH_AUTH_PASSWORD，或改用 TIDEWATCH_HOST=127.0.0.1。'
        )
    return host


def run(app):
    port = int(os.getenv('TIDEWATCH_PORT', '5000'))
    host = resolve_host()
    if '--reload-worker' in sys.argv:
        serve(app, port, host)
        return
    if os.getenv('TIDEWATCH_RELOAD', 'true').lower() not in {'true', '1', 'yes'}:
        uvicorn.run(app, host=host, port=port)
        return

    logger.info('Tidewatch: Python auto-reload enabled')
    try:
        while True:
            baseline = sources()
            with subprocess.Popen(
                [sys.executable, str(ROOT / 'app.py'), '--reload-worker'],
                stdin=subprocess.PIPE,
            ) as child:
                try:
                    while True:
                        time.sleep(0.7)
                        if sources() != baseline:
                            logger.info('Python source changed. Reloading...')
                            break
                        if child.poll() == 0:
                            return
                        if child.returncode is not None:
                            logger.warning('Startup failed. Waiting for source changes...')
                            while sources() == baseline:
                                time.sleep(0.7)
                            break
                finally:
                    child.stdin.close()
                    try:
                        child.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        child.kill()
    except KeyboardInterrupt:
        return
