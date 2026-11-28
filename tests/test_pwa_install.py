"""
The PWA can be installed behind Cloudflare Access.

Access guards the whole domain, so every request without its session cookie is
redirected to the Access login page. A browser fetches the web app manifest
WITHOUT cookies unless the link says `crossorigin="use-credentials"`, so it got
the login page, and Chrome on Android said "This app cannot be installed" with
a generic letter icon (LEARNINGS 2026-11-28). The service worker script, the
favicon and the installer's icon download are same-origin requests that carry
the cookie already.

The browser test serves the built app through the live static handler
(api.main._SpaStaticFiles, with its no-cache headers) behind an Access-like
gate, and asks Chromium's installer what it sees, signed in.

The browser test needs node, the frontend dev dependencies and Chromium:
    cd frontend && npm install && npx playwright install chromium
"""

import json
import os
import shutil
import subprocess
import threading
import time
from html.parser import HTMLParser
from pathlib import Path

import pytest

from api.main import _SpaStaticFiles
from tests.test_results_photos_e2e import _free_port

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
DRIVER = Path(__file__).resolve().parent / "e2e" / "install.mjs"
COOKIE = {"name": "CF_Authorization", "value": "signed-in"}

needs_browser = pytest.mark.skipif(
    shutil.which("node") is None or not (FRONTEND / "node_modules" / "playwright").is_dir(),
    reason="needs node and frontend dev dependencies (cd frontend && npm install)",
)


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "link":
            self.links.append(dict(attrs))


def _manifest_link(html: str) -> dict:
    parser = _Links()
    parser.feed(html)
    [link] = [a for a in parser.links if a.get("rel") == "manifest"]
    return link


def test_manifest_link_sends_credentials():
    """Without it the manifest request carries no cookie, and Access answers with its login page."""
    link = _manifest_link((FRONTEND / "index.html").read_text())
    assert link["href"] == "/manifest.webmanifest"
    assert link.get("crossorigin") == "use-credentials"


@pytest.fixture(scope="module")
def dist(tmp_path_factory):
    out = tmp_path_factory.mktemp("dist")
    subprocess.run(
        ["node", "node_modules/vite/bin/vite.js", "build",
         "--outDir", str(out), "--emptyOutDir", "--logLevel", "warn"],
        cwd=FRONTEND, check=True, timeout=300, env=dict(os.environ),
    )
    return out


@needs_browser
def test_built_shell_keeps_the_attribute(dist):
    link = _manifest_link((dist / "index.html").read_text())
    assert link.get("crossorigin") == "use-credentials"


def _access_gate(static, seen: list):
    """An ASGI app: like Cloudflare Access, no session cookie -> 302 to the login page."""
    from starlette.responses import HTMLResponse, RedirectResponse

    async def app(scope, receive, send):
        if scope["type"] != "http":
            return await static(scope, receive, send)
        if scope["path"] == "/cdn-cgi/access/login":
            return await HTMLResponse("<html><body>Sign in</body></html>")(scope, receive, send)
        headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        signed_in = f"{COOKIE['name']}={COOKIE['value']}" in headers.get("cookie", "")
        seen.append({"path": scope["path"], "dest": headers.get("sec-fetch-dest"),
                     "cookie": signed_in})
        if not signed_in:
            target = "/cdn-cgi/access/login?redirect_url=" + scope["path"]
            return await RedirectResponse(target, status_code=302)(scope, receive, send)
        return await static(scope, receive, send)

    return app


@pytest.fixture
def gated_site(dist):
    import uvicorn

    seen = []
    port = _free_port()
    app = _access_gate(_SpaStaticFiles(directory=dist, html=True), seen)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            raise RuntimeError("test server did not start")
        time.sleep(0.05)
    # The live host name, mapped to this server by the driver.
    yield f"http://photorank.job-joseph.com:{port}/", seen
    server.should_exit = True
    thread.join(timeout=10)


@needs_browser
def test_installable_behind_access(gated_site, tmp_path):
    url, seen = gated_site
    proc = subprocess.run(
        ["node", str(DRIVER)],
        input=json.dumps({"url": url, "cookie": COOKIE, "profileDir": str(tmp_path / "profile")}),
        capture_output=True, text=True, timeout=180, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    if "skip" in out:
        pytest.skip(f"Chromium unavailable ({out['skip']}); run: npx playwright install chromium")

    assert out["manifestUrl"].endswith("/manifest.webmanifest")  # not the login page
    assert out["manifestErrors"] == []
    assert out["manifestName"] == "PhotoRank"
    assert out["installabilityErrors"] == []
    assert out["primaryIcon"]  # the installer downloaded the icon

    # Every request reached the app with the cookie, none was sent to the login
    # page: the manifest, the icons (as images: favicon and installer) and sw.js.
    dests = {(r["dest"], r["path"]) for r in seen}
    assert ("manifest", "/manifest.webmanifest") in dests
    assert ("serviceworker", "/sw.js") in dests
    assert ("image", "/icons/icon-192.png") in dests
    assert [r for r in seen if not r["cookie"]] == []
