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


def _login(base):
    """Exchange the run token for the HttpOnly session cookie."""
    request = urllib.request.Request(base + f"/?t={web_app.TOKEN}")
    with urllib.request.urlopen(request, timeout=5) as response:
        cookie = response.headers.get("Set-Cookie", "")
        assert response.status == 200
    return cookie.split(";")[0], cookie


def test_page_uses_csrf_and_hides_run_token():
    server = _serve()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        _, cookie = _login(base)
        assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
        body = _get(base + "/?t=" + web_app.TOKEN)[1]
        assert web_app.CSRF_TOKEN in body
        assert web_app.TOKEN not in body
        assert "X-Mybot-CSRF" in body
    finally:
        server.shutdown()


def test_security_headers_are_sent():
    server = _serve()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        with urllib.request.urlopen(base + f"/?t={web_app.TOKEN}", timeout=5) as response:
            headers = response.headers
        assert headers["Cache-Control"] == "no-store"
        assert headers["Referrer-Policy"] == "no-referrer"
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["X-Frame-Options"] == "DENY"
        assert "default-src 'self'" in headers["Content-Security-Policy"]
    finally:
        server.shutdown()


def test_api_requires_session_and_csrf():
    server = _serve()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        cookie, _ = _login(base)
        path = base + "/api/approve"
        payload = json.dumps({"session": "s1", "allow": True}).encode()

        for headers in (
            {"Content-Type": "application/json"},
            {"Content-Type": "application/json", "Cookie": cookie},
            {"Content-Type": "application/json", "X-Mybot-CSRF": web_app.CSRF_TOKEN},
        ):
            request = urllib.request.Request(path, data=payload, headers=headers)
            try:
                urllib.request.urlopen(request, timeout=5)
                raise AssertionError("request should have been rejected")
            except urllib.error.HTTPError as exc:
                assert exc.code == 403

        request = urllib.request.Request(
            path,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Cookie": cookie,
                "X-Mybot-CSRF": web_app.CSRF_TOKEN,
            },
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            assert response.status == 200
            assert json.loads(response.read()) == {"ok": True}
    finally:
        server.shutdown()


def test_lan_bind_requires_authentication(monkeypatch):
    monkeypatch.setattr(web_app, "AUTH_USER", "")
    monkeypatch.setattr(web_app, "AUTH_PASSWORD", "")
    monkeypatch.delenv("MYBOT_ALLOW_LAN", raising=False)
    assert web_app._lan_bind_allowed("127.0.0.1")
    assert not web_app._lan_bind_allowed("0.0.0.0")
    monkeypatch.setenv("MYBOT_ALLOW_LAN", "1")
    assert web_app._lan_bind_allowed("0.0.0.0")
    monkeypatch.delenv("MYBOT_ALLOW_LAN")
    monkeypatch.setattr(web_app, "AUTH_USER", "u")
    monkeypatch.setattr(web_app, "AUTH_PASSWORD", "p")
    assert web_app._lan_bind_allowed("0.0.0.0")
