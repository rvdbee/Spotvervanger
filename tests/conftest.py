"""Gedeeld voor alle tests.

Sinds 9.3b2 (spotapp/auth.py) hangt wat een verzoek mag af van waar het vandaan komt (de pc zelf of het netwerk), en
heeft elke wijziging (POST e.d.) het CSRF-token van de pagina nodig. De gewone tests doen wat de browser op de pc
zelf doet: TestClient komt standaard van 127.0.0.1 en stuurt het token mee, zoals app.js. Tests die het netwerk
nadoen of juist een ontbrekend token, geven zelf een adres (client=...) of een eigen X-CSRF-Token mee (ook leeg).
"""
import httpx
from starlette import testclient

_init = testclient.TestClient.__init__
_request = testclient.TestClient.request


def _from_this_pc(self, app, *args, client=("127.0.0.1", 50000), **kw):
    _init(self, app, *args, client=client, **kw)


def _with_csrf(self, method, url, *args, headers=None, **kw):
    if method.upper() in ("POST", "PUT", "PATCH", "DELETE") and "x-csrf-token" not in httpx.Headers(headers or {}):
        token = _request(self, "GET", "/api/auth").json().get("csrf", "")
        headers = {**dict(httpx.Headers(headers or {})), "X-CSRF-Token": token}
    return _request(self, method, url, *args, headers=headers, **kw)


testclient.TestClient.__init__ = _from_this_pc
testclient.TestClient.request = _with_csrf
