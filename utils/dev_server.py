"""Local reload supervisor. A pipe also works without a Windows console."""
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import uvicorn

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


def serve(app, port):
    server = uvicorn.Server(uvicorn.Config(app, host='0.0.0.0', port=port))

    def stop_on_eof():
        # The supervisor closes this pipe on reload or exit.
        os.read(0, 1)
        server.should_exit = True

    threading.Thread(target=stop_on_eof, daemon=True).start()
    server.run()


def run(app):
    port = int(os.getenv('TIDEWATCH_PORT', '5000'))
    if '--reload-worker' in sys.argv:
        serve(app, port)
        return
    if os.getenv('TIDEWATCH_RELOAD', 'true').lower() not in {'true', '1', 'yes'}:
        uvicorn.run(app, host='0.0.0.0', port=port)
        return

    print('Tidewatch: Python auto-reload enabled', flush=True)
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
                            print('Python source changed. Reloading...', flush=True)
                            break
                        if child.poll() == 0:
                            return
                        if child.returncode is not None:
                            print('Startup failed. Waiting for source changes...', flush=True)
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
