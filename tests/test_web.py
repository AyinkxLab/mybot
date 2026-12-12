import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import web_app


def _serve():
    server = ThreadingHTTPServer(("127.0.0.1", 0), web_app.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, ""


def test_page_needs_the_run_token():
    server = _serve()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        assert _get(base + "/")[0] == 403
        assert _get(base + "/?t=wrong")[0] == 403
        status, body = _get(base + f"/?t={web_app.TOKEN}")
        assert status == 200 and "MYBOT" in body
        assert "__MODEL__" not in body
    finally:
        server.shutdown()


def test_api_rejects_missing_token():
    server = _serve()
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}/api/chat",
            data=b"",
            headers={"Content-Type": "application/json"},
        )
        try:
            urllib.request.urlopen(request, timeout=5)
            raise AssertionError("request should have been rejected")
        except urllib.error.HTTPError as exc:
            assert exc.code == 403
    finally:
        server.shutdown()

def test_basic_auth_helper(monkeypatch):
    import base64

    import web_app

    monkeypatch.setattr(web_app, "AUTH_USER", "u")
    monkeypatch.setattr(web_app, "AUTH_PASSWORD", "p")
    good = "Basic " + base64.b64encode(b"u:p").decode()
    bad = "Basic " + base64.b64encode(b"u:x").decode()
    assert web_app._basic_ok(good)
    assert not web_app._basic_ok(bad)
    assert not web_app._basic_ok("")
    monkeypatch.setattr(web_app, "AUTH_USER", "")
    assert web_app._basic_ok("")
