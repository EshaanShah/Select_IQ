"""B-13: give every browser an anonymous, private identity through an HttpOnly cookie.

There are no accounts. The cookie holds a random token; the server only ever stores its
SHA-256 hash as the project owner, so a database copy does not reveal usable cookies. A
missing or malformed cookie is replaced by a fresh token, which simply starts an empty
history. Cookies (unlike custom headers) also reach <img> thumbnail requests.
"""

import hashlib
import re
import secrets
from http.cookies import CookieError, SimpleCookie

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from selectiq.domain.access import acting_as

VISITOR_COOKIE = "selectiq_visitor"
COOKIE_MAX_AGE_SECONDS = 180 * 24 * 60 * 60
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{43}$")  # secrets.token_urlsafe(32)


def owner_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class VisitorMiddleware:
    def __init__(self, app: ASGIApp, secure: bool = False) -> None:
        self.app = app
        self.secure = secure

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        token = _cookie_token(scope)
        issued = token is None
        if token is None:
            token = secrets.token_urlsafe(32)

        async def send_with_cookie(message: Message) -> None:
            if issued and message["type"] == "http.response.start":
                MutableHeaders(scope=message).append("set-cookie", self._cookie(token))
            await send(message)

        with acting_as(owner_hash(token)):
            await self.app(scope, receive, send_with_cookie)

    def _cookie(self, token: str) -> str:
        attributes = f"{VISITOR_COOKIE}={token}; HttpOnly; Max-Age={COOKIE_MAX_AGE_SECONDS}; Path=/; SameSite=lax"
        return attributes + ("; Secure" if self.secure else "")


def _cookie_token(scope: Scope) -> str | None:
    for name, value in scope.get("headers", ()):
        if name != b"cookie":
            continue
        cookies = SimpleCookie()
        try:
            cookies.load(value.decode("latin-1"))
        except CookieError:  # a malformed Cookie header starts a fresh identity
            return None
        morsel = cookies.get(VISITOR_COOKIE)
        if morsel is not None and _TOKEN.fullmatch(morsel.value):
            return morsel.value
    return None
