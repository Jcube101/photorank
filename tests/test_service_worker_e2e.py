"""
The service worker never stands in for an API path (frontend/public/sw.js).

Opening /shoot/limits as a page must show the API's JSON, or fail when
offline, and never the app shell; and the worker must never save an API
response as the offline shell. Before 2026-11-29 its navigation handler saved
every page it fetched as /index.html, so opening /shoot/limits once replaced
the offline shell with JSON, and offline the API path showed the app.

On the live host the worker steps aside for every request (job-joseph.com;
V2-PLAN Q15), so this runs on 127.0.0.1, where it is active.

Needs node, the frontend dev dependencies and Chromium:
    cd frontend && npm install && npx playwright install chromium
"""

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from api.main import _SpaStaticFiles
from tests.test_results_photos_e2e import _free_port

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
DRIVER = Path(__file__).resolve().parent / "e2e" / "service_worker.mjs"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or not (FRONTEND / "node_modules" / "playwright").is_dir(),
    reason="needs node and frontend dev dependencies (cd frontend && npm install)",
)


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    import uvicorn
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse
    from starlette.routing import Mount, Route

    dist = tmp_path_factory.mktemp("dist")
    subprocess.run(
        ["node", "node_modules/vite/bin/vite.js", "build",
         "--outDir", str(dist), "--emptyOutDir", "--logLevel", "warn"],
        cwd=FRONTEND, check=True, timeout=300, env=dict(os.environ),
    )

    def limits(request):
        return JSONResponse({"status": "ok", "sweep_ok": True}, headers={"Cache-Control": "no-store"})

    app = Starlette(routes=[Route("/shoot/limits", limits),
                            Mount("/", _SpaStaticFiles(directory=dist, html=True))])
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            raise RuntimeError("test server did not start")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/"
    server.should_exit = True
    thread.join(timeout=10)


def test_an_api_path_is_never_the_app_shell(site):
    proc = subprocess.run(["node", str(DRIVER)], input=json.dumps({"url": site}),
                          capture_output=True, text=True, timeout=180, check=False)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    if "skip" in out:
        pytest.skip(f"Chromium unavailable ({out['skip']}); run: npx playwright install chromium")

    assert out["online"]["shell"] is False and '"sweep_ok"' in out["online"]["text"]
    # The offline shell is still the app, not the JSON just opened.
    assert out["cachedShell"]["html"] is True and "text/html" in out["cachedShell"]["type"]
    assert "error" in out["offlineApi"]                     # offline: the browser's error page
    assert out["offlineApp"]["shell"] is True               # the app itself still opens offline
