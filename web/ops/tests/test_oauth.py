"""OAuth sign-in for the websites' MCP server (ops/oauth.py): an AI app registers, an ExCon login
allows it, the app gets a token (PKCE), uses it and refreshes it."""

import base64
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

from django.test import Client

from ops.models import McpToken, OAuthClient
from ops.tests.test_mcp import rpc
from ops.tests.test_ops import participant

VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
BACK = "https://claude.example/api/mcp/auth_callback"


def register(c):
    r = c.post("/oauth/register", json.dumps({"client_name": "Claude", "redirect_uris": [BACK]}),
               content_type="application/json")
    assert r.status_code == 201, r.content
    return r.json()["client_id"]


def auth_url(cid, **extra):
    q = {"response_type": "code", "client_id": cid, "redirect_uri": BACK, "code_challenge": CHALLENGE,
         "code_challenge_method": "S256", "state": "xyz", **extra}
    return "/oauth/authorize?" + "&".join(f"{k}={v}" for k, v in q.items())


def test_an_ai_app_signs_in_with_an_excon_login(excon):
    app = Client()
    r = rpc(app, None, "ping")
    assert r.status_code == 401 and "resource_metadata=" in r["WWW-Authenticate"]
    meta = app.get("/.well-known/oauth-protected-resource").json()
    assert meta["resource"].endswith("/mcp/")
    server = app.get("/.well-known/oauth-authorization-server").json()
    assert server["code_challenge_methods_supported"] == ["S256"] and server["registration_endpoint"].endswith("/oauth/register")
    cid = register(app)
    assert app.get(auth_url(cid)).status_code == 302  # not signed in: to the sign-in page
    page = excon.get(auth_url(cid))
    assert page.status_code == 200 and b"Allow Claude" in page.content
    form = {k: v[0] for k, v in parse_qs(urlsplit(auth_url(cid)).query).items()}
    r = excon.post("/oauth/authorize", {**form, "allow": "1"})
    loc = urlsplit(r["Location"])
    assert r.status_code == 302 and loc.netloc == "claude.example"
    q = parse_qs(loc.query)
    assert q["state"] == ["xyz"]
    code = q["code"][0]
    bad = app.post("/oauth/token", {"grant_type": "authorization_code", "code": code, "client_id": cid,
                                    "redirect_uri": BACK, "code_verifier": "w" * 64})
    assert bad.status_code == 400  # wrong verifier: and the code is spent
    r = excon.post("/oauth/authorize", {**form, "allow": "1"})
    code = parse_qs(urlsplit(r["Location"]).query)["code"][0]
    tok = app.post("/oauth/token", {"grant_type": "authorization_code", "code": code, "client_id": cid,
                                    "redirect_uri": BACK, "code_verifier": VERIFIER}).json()
    assert tok["token_type"] == "Bearer" and tok["expires_in"] > 0
    assert rpc(app, tok["access_token"], "ping").status_code == 200
    again = app.post("/oauth/token", {"grant_type": "authorization_code", "code": code, "client_id": cid,
                                      "redirect_uri": BACK, "code_verifier": VERIFIER})
    assert again.status_code == 400  # a code works once
    new = app.post("/oauth/token", {"grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                                    "client_id": cid}).json()
    assert rpc(app, new["access_token"], "ping").status_code == 200
    assert rpc(app, tok["access_token"], "ping").status_code == 401  # rotated
    assert app.post("/oauth/token", {"grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                                     "client_id": cid}).status_code == 400
    assert "Claude" in excon.get("/websites/").content.decode()  # listed with the keys, to revoke
    McpToken.objects.filter(revoked_at__isnull=True).update(revoked_at="2030-01-01T00:00Z")
    assert rpc(app, new["access_token"], "ping").status_code == 401


def test_the_sign_in_refuses_what_it_should(excon):
    app = Client()
    for uris in ([], ["http://evil.example/cb"], ["javascript:alert(1)"]):
        r = app.post("/oauth/register", json.dumps({"redirect_uris": uris}), content_type="application/json")
        assert r.status_code == 400, uris
    cid = register(app)
    r = excon.get(auth_url(cid).replace(BACK, "https://evil.example/cb"))
    assert r.status_code == 400 and OAuthClient.objects.count() == 1
    r = excon.get(auth_url(cid, code_challenge_method="plain"))
    assert r.status_code == 302 and "error=invalid_request" in r["Location"]
    pa = participant("a")
    assert pa.get(auth_url(cid)).status_code == 403
    r = excon.post("/oauth/authorize", {**{k: v[0] for k, v in parse_qs(urlsplit(auth_url(cid)).query).items()}, "allow": "0"})
    assert "error=access_denied" in r["Location"]
