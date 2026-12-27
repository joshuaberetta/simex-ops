"""OAuth 2.1 sign-in for the websites' MCP server (ops/mcp.py), so AI apps that add servers by web
sign-in (claude.ai's connectors, ChatGPT, ...) can connect with an ExCon login instead of a pasted
key. The MCP authorization spec, as small as it goes:

    /.well-known/oauth-protected-resource      the server's metadata (RFC 9728): who signs it in
    /.well-known/oauth-authorization-server    this one's (RFC 8414)
    /oauth/register                            dynamic client registration (RFC 7591)
    /oauth/authorize                           an ExCon login allows the app (PKCE S256 only)
    /oauth/token                               code (with its verifier) or refresh token for a token

A token is an McpToken (client set, expires_at), listed and revoked with the hand-made keys under
Websites → AI apps; refresh tokens rotate. Codes, tokens and secrets are kept as sha256 only."""

import base64
import hashlib
import json
import secrets
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.csrf import csrf_exempt

from . import mcp
from .models import McpToken, OAuthClient, OAuthCode, audit

ACCESS_HOURS = 8
REFRESH_DAYS = 30
CODE_MINUTES = 10
REGISTER_PER_HOUR = 30  # per address
MAX_UNCLAIMED = 200  # apps registered that nobody has signed in yet, in all
UNCLAIMED_MINUTES = 24 * 60  # ... and how long one is kept: an app signs in when its user gets to it, and
# few register again if their client id is gone (MAX_UNCLAIMED is what bounds the table)


def _sha(v):
    return hashlib.sha256(v.encode()).hexdigest()


def issuer():
    return settings.PUBLIC_URL.rstrip("/")


def resource():
    return issuer() + "/mcp/"


def resource_metadata_url():
    return issuer() + "/.well-known/oauth-protected-resource"


def _cors(r):
    r["Access-Control-Allow-Origin"] = "*"
    r["Access-Control-Allow-Headers"] = "Authorization, Content-Type, Mcp-Protocol-Version, Mcp-Session-Id"
    r["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    r["Cache-Control"] = "no-store"
    return r


def _json(data, status=200):
    return _cors(JsonResponse(data, status=status))


def _error(code, description, status=400):
    return _json({"error": code, "error_description": description}, status)


def protected_resource(request):
    if request.method == "OPTIONS":
        return _cors(HttpResponse(status=204))
    return _json({"resource": resource(), "authorization_servers": [issuer()], "scopes_supported": list(mcp.SCOPES),
                  "bearer_methods_supported": ["header"], "resource_name": "SimexOS"})


def server_metadata(request):
    if request.method == "OPTIONS":
        return _cors(HttpResponse(status=204))
    base = issuer()
    return _json({"issuer": base, "authorization_endpoint": base + "/oauth/authorize",
                  "token_endpoint": base + "/oauth/token", "registration_endpoint": base + "/oauth/register",
                  "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
                  "code_challenge_methods_supported": ["S256"], "scopes_supported": list(mcp.SCOPES),
                  "token_endpoint_auth_methods_supported": ["none", "client_secret_post", "client_secret_basic"]})


def _redirect_ok(uri):
    try:
        p = urlsplit(uri)
    except ValueError:
        return False
    if p.fragment or not p.scheme:
        return False
    if p.scheme == "https":
        return bool(p.hostname)
    if p.scheme == "http":
        return p.hostname in ("localhost", "127.0.0.1", "::1")
    return p.scheme not in ("javascript", "data", "file", "vbscript", "blob")  # an app's own scheme


@csrf_exempt
def register(request):
    if request.method == "OPTIONS":
        return _cors(HttpResponse(status=204))
    if request.method != "POST":
        return _error("invalid_request", "POST the client's metadata", 405)
    from . import throttle
    ip = throttle.client_ip(request)
    if throttle.blocked("oauth-reg", ip, REGISTER_PER_HOUR):
        return _error("invalid_request", "too many registrations from here: try again later", 429)
    throttle.hit("oauth-reg", ip, 3600)
    prune()
    # Registering needs no login, so what it may leave behind is capped whoever asks, from wherever.
    if OAuthClient.objects.filter(tokens__isnull=True).count() >= MAX_UNCLAIMED:
        return _error("invalid_request", "too many apps are waiting to be signed in: try again later", 429)
    try:
        meta = json.loads(request.body or b"{}")
    except ValueError:
        return _error("invalid_client_metadata", "not JSON")
    uris = meta.get("redirect_uris")
    if not isinstance(uris, list) or not uris or len(uris) > 10 or not all(isinstance(u, str) and len(u) < 1000 and _redirect_ok(u) for u in uris):
        return _error("invalid_redirect_uri", "redirect_uris: https, http on localhost, or an app's own scheme")
    method = meta.get("token_endpoint_auth_method") or "none"
    if method not in ("none", "client_secret_post", "client_secret_basic"):
        return _error("invalid_client_metadata", "token_endpoint_auth_method: none, client_secret_post or client_secret_basic")
    client_id, secret = "mcp-" + secrets.token_urlsafe(18), ""
    if method != "none":
        secret = secrets.token_urlsafe(32)
    c = OAuthClient.objects.create(client_id=client_id, secret_digest=_sha(secret) if secret else "",
                                   name=str(meta.get("client_name") or "AI app")[:120], redirect_uris=uris)
    out = {"client_id": c.client_id, "client_id_issued_at": int(c.created_at.timestamp()), "client_name": c.name,
           "redirect_uris": uris, "token_endpoint_auth_method": method,
           "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]}
    if secret:
        out.update(client_secret=secret, client_secret_expires_at=0)
    return _json(out, 201)


def authorize(request):
    """An ExCon login allows (or not) an app to change the websites in its name."""
    q = request.POST if request.method == "POST" else request.GET
    client = OAuthClient.objects.filter(client_id=q.get("client_id", "")).first()
    uri = q.get("redirect_uri", "")
    if not client or uri not in client.redirect_uris:  # never send anyone to an address not registered
        return render(request, "ops/oauth_error.html", {"why": "This app isn't registered here, or asked to be sent "
                                                               "back to an address it didn't register."}, status=400)

    def back(**params):
        if q.get("state"):
            params["state"] = q["state"]
        return redirect(uri + ("&" if "?" in uri else "?") + urlencode(params))

    # Anyone can register an app with any address to be sent back to, so nobody is sent there, not
    # even with an error, before an ExCon login is signed in: this is no open redirect.
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    may = mcp.allowed_scopes(request.user)
    if not may:
        return render(request, "ops/oauth_error.html", {"why": "Only ExCon and persona desk logins can connect an app."},
                      status=403)
    if q.get("response_type") != "code":
        return back(error="unsupported_response_type")
    if q.get("code_challenge_method") != "S256" or not 43 <= len(q.get("code_challenge", "")) <= 128:
        return back(error="invalid_request", error_description="PKCE with S256 is required")
    if q.get("resource") and q["resource"].rstrip("/") != resource().rstrip("/"):
        return back(error="invalid_target", error_description="this server signs in only for " + resource())
    if request.method == "POST":
        if request.POST.get("allow") != "1":
            return back(error="access_denied")
        code = secrets.token_urlsafe(32)
        # What the person ticked on the consent page, within what their login may give: never
        # what the app asked for by itself.
        scopes = mcp.clean_scopes(request.user, request.POST.getlist("allow_scope"))
        OAuthCode.objects.create(digest=_sha(code), client=client, user=request.user, redirect_uri=uri, scopes=scopes,
                                 challenge=q["code_challenge"], expires_at=timezone.now() + timedelta(minutes=CODE_MINUTES))
        audit("mcp_oauth_allow", json.dumps({"client": client.name, "client_id": client.client_id, "scopes": scopes}),
              request.user.username)
        return back(code=code)
    asked = (q.get("scope") or "").split()
    return render(request, "ops/oauth_consent.html", {
        "scopes": [(k, label, k in asked or (not [a for a in asked if a in may] and k == may[0])) for k, label in mcp.SCOPES.items() if k in may],
        "client": client, "params": [(k, q.get(k)) for k in ("client_id", "redirect_uri", "response_type", "state",
                                                             "code_challenge", "code_challenge_method", "scope", "resource")
                                     if q.get(k) is not None],
        "host": urlsplit(uri).hostname or urlsplit(uri).scheme})


def _client_auth(request):
    """The client the token request is from, its secret checked if it has one; else None."""
    cid, secret = request.POST.get("client_id", ""), request.POST.get("client_secret", "")
    h = request.headers.get("Authorization", "")
    if h.startswith("Basic "):
        try:
            cid, _, secret = base64.b64decode(h[6:]).decode().partition(":")
        except (ValueError, UnicodeDecodeError):
            return None
    c = OAuthClient.objects.filter(client_id=cid).first()
    if not c or (c.secret_digest and not constant_time_compare(_sha(secret), c.secret_digest)):
        return None
    return c


def _issue(client, user, name="", scopes="websites"):
    access, refresh = "smx_" + secrets.token_urlsafe(32), "smr_" + secrets.token_urlsafe(32)
    now = timezone.now()
    scopes = " ".join(s for s in scopes.split() if s in mcp.allowed_scopes(user))
    McpToken.objects.create(user=user, client=client, name=(name or client.name)[:80], prefix=access[:10], scopes=scopes,
                            digest=_sha(access), expires_at=now + timedelta(hours=ACCESS_HOURS),
                            refresh_digest=_sha(refresh), refresh_expires_at=now + timedelta(days=REFRESH_DAYS))
    return _json({"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_HOURS * 3600,
                  "refresh_token": refresh, "scope": scopes})


@csrf_exempt
def token(request):
    if request.method == "OPTIONS":
        return _cors(HttpResponse(status=204))
    if request.method != "POST":
        return _error("invalid_request", "POST", 405)
    client = _client_auth(request)
    if not client:
        return _error("invalid_client", "unknown client or wrong secret", 401)
    grant = request.POST.get("grant_type")
    now = timezone.now()
    if grant == "authorization_code":
        code = OAuthCode.objects.filter(digest=_sha(request.POST.get("code", "")), client=client).select_related("user").first()
        if not code or code.used or code.expires_at < now or code.redirect_uri != request.POST.get("redirect_uri", code.redirect_uri):
            return _error("invalid_grant", "the code is unknown, used or out of date")
        verifier = request.POST.get("code_verifier", "")
        expect = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        OAuthCode.objects.filter(id=code.id).update(used=True)
        if not verifier or not constant_time_compare(expect, code.challenge):
            return _error("invalid_grant", "the code_verifier doesn't match")
        if not [s for s in code.scopes.split() if s in mcp.allowed_scopes(code.user)]:
            return _error("invalid_grant", "that login may no longer connect an app")
        return _issue(client, code.user, scopes=code.scopes)
    if grant == "refresh_token":
        t = McpToken.objects.filter(refresh_digest=_sha(request.POST.get("refresh_token", "")), client=client,
                                    revoked_at__isnull=True).select_related("user").first()
        if not t or (t.refresh_expires_at and t.refresh_expires_at < now) or not mcp.scopes_of(t):
            return _error("invalid_grant", "the refresh token is unknown, revoked or out of date")
        McpToken.objects.filter(id=t.id).update(revoked_at=now, refresh_digest=None)  # rotated
        return _issue(client, t.user, t.name, scopes=t.scopes)
    return _error("unsupported_grant_type", "authorization_code or refresh_token")


def prune():
    """Codes over a day old, apps registered over an hour ago that never got a token."""
    now = timezone.now()
    OAuthCode.objects.filter(expires_at__lt=now - timedelta(days=1)).delete()
    OAuthClient.objects.filter(created_at__lt=now - timedelta(minutes=UNCLAIMED_MINUTES), tokens__isnull=True).delete()
