"""Password login for the deployed site, as a page with a cookie.

HTTP basic auth (Caddy's basicauth) has no prompt in in-app browsers such as the Google app, so
the site showed a blank page there. This middleware serves its own login page instead and keeps
the session in a signed cookie, which every browser supports.

It is active when DESKMATE_PASSWORD is set. With DESKMATE_REQUIRE_LOGIN=1 (the systemd service)
and no password, the site refuses every request instead of running open.
"""
import hashlib
import hmac
import html
import os
import time
from http.cookies import SimpleCookie
from urllib.parse import parse_qs

COOKIE = "dm_session"
SESSION_DAYS = 30
MAX_FAILURES = 5          # per client address ...
FAILURE_WINDOW = 600      # ... within this many seconds, then logins are refused until the window passes

LOGIN_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>DeskMate</title>
<style>
body{{font-family:-apple-system,system-ui,sans-serif;display:flex;min-height:100dvh;margin:0;align-items:center;justify-content:center;background:#f4f4f5}}
form{{background:#fff;padding:28px;border-radius:12px;box-shadow:0 1px 4px #0002;width:min(320px,86vw);display:flex;flex-direction:column;gap:12px}}
h1{{font-size:20px;margin:0 0 4px}}input{{font-size:16px;padding:10px;border:1px solid #ccc;border-radius:8px}}
button{{font-size:16px;padding:10px;border:0;border-radius:8px;background:#2563eb;color:#fff}}p{{color:#b91c1c;margin:0;font-size:14px}}
</style></head><body><form method="post" action="/login">
<h1>DeskMate</h1><input type="password" name="password" placeholder="Password" autofocus autocomplete="current-password">
{error}<button type="submit">Log in</button></form></body></html>"""


class AuthMiddleware:
    def __init__(self, app, password: str | None, required: bool = False):
        self.app = app
        self.password = password or ""
        self.required = required
        # The signing key changes with the password, so changing the password logs everyone out.
        self.key = hashlib.sha256(("deskmate-session:" + self.password).encode()).digest()
        self.failures: dict[str, list[float]] = {}

    @classmethod
    def from_env(cls, app):
        password = os.getenv("DESKMATE_PASSWORD", "").strip()
        required = os.getenv("DESKMATE_REQUIRE_LOGIN") == "1"
        if not password and not required:
            return app                      # local development: no login
        return cls(app, password, required)

    # --- sessions -------------------------------------------------------------------------
    def _sign(self, expires: int) -> str:
        mac = hmac.new(self.key, str(expires).encode(), hashlib.sha256).hexdigest()
        return f"{expires}.{mac}"

    def _valid(self, token: str) -> bool:
        try:
            expires_s, mac = token.split(".", 1)
            expires = int(expires_s)
        except ValueError:
            return False
        good = hmac.new(self.key, expires_s.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(mac, good) and expires > time.time()

    @staticmethod
    def _headers(scope) -> dict[str, str]:
        return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}

    def _logged_in(self, scope) -> bool:
        cookie = SimpleCookie()
        try:
            cookie.load(self._headers(scope).get("cookie", ""))
        except Exception:
            return False
        morsel = cookie.get(COOKIE)
        return bool(morsel) and self._valid(morsel.value)

    @staticmethod
    def _client(scope) -> str:
        forwarded = AuthMiddleware._headers(scope).get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return (scope.get("client") or ("?",))[0]

    def _blocked(self, client: str) -> bool:
        now = time.time()
        recent = [t for t in self.failures.get(client, []) if now - t < FAILURE_WINDOW]
        self.failures[client] = recent
        return len(recent) >= MAX_FAILURES

    # --- responses --------------------------------------------------------------------------
    @staticmethod
    async def _send(send, status: int, body: bytes = b"", headers: list[tuple[bytes, bytes]] | None = None,
                    content_type: bytes = b"text/plain; charset=utf-8"):
        hdrs = [(b"content-type", content_type), (b"cache-control", b"no-store")] + (headers or [])
        await send({"type": "http.response.start", "status": status, "headers": hdrs})
        await send({"type": "http.response.body", "body": body})

    async def _login_page(self, send, error: str = "", status: int = 200):
        err = f"<p>{html.escape(error)}</p>" if error else ""
        await self._send(send, status, LOGIN_PAGE.format(error=err).encode(), content_type=b"text/html; charset=utf-8")

    @staticmethod
    async def _read_body(receive, limit: int = 4096) -> bytes:
        body = b""
        while True:
            msg = await receive()
            body += msg.get("body", b"")
            if len(body) > limit or not msg.get("more_body"):
                return body[:limit]

    def _cookie_header(self, value: str, max_age: int) -> tuple[bytes, bytes]:
        return (b"set-cookie", f"{COOKIE}={value}; Path=/; Max-Age={max_age}; HttpOnly; Secure; SameSite=Lax".encode())

    # --- ASGI ---------------------------------------------------------------------------------
    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)

        if not self.password:   # required but not configured: stay closed
            if scope["type"] == "websocket":
                await receive()
                return await send({"type": "websocket.close", "code": 1008})
            return await self._send(send, 503, b"Login is required but DESKMATE_PASSWORD is not set on the server.")

        path = scope.get("path", "/")
        method = scope.get("method", "GET")

        if scope["type"] == "http" and path == "/login":
            if method == "POST":
                client = self._client(scope)
                if self._blocked(client):
                    return await self._login_page(send, "Too many attempts. Try again in a few minutes.", 429)
                form = parse_qs((await self._read_body(receive)).decode(errors="replace"))
                given = (form.get("password") or [""])[0]
                if hmac.compare_digest(given.encode(), self.password.encode()):
                    self.failures.pop(client, None)
                    expires = int(time.time()) + SESSION_DAYS * 86400
                    return await self._send(send, 303, headers=[(b"location", b"/"),
                                                                self._cookie_header(self._sign(expires), SESSION_DAYS * 86400)])
                self.failures.setdefault(client, []).append(time.time())
                return await self._login_page(send, "Wrong password.", 401)
            return await self._login_page(send)

        if scope["type"] == "http" and path == "/logout":
            return await self._send(send, 303, headers=[(b"location", b"/login"), self._cookie_header("", 0)])

        if self._logged_in(scope):
            if scope["type"] == "http" and path == "/auth/check":
                return await self._send(send, 204)
            return await self.app(scope, receive, send)

        if scope["type"] == "websocket":
            await receive()
            return await send({"type": "websocket.close", "code": 1008})
        if path == "/auth/check" or path.startswith("/socket.io"):
            return await self._send(send, 401, b"login required")
        return await self._send(send, 303, headers=[(b"location", b"/login")])
