"""Security headers on every response.

- Content-Security-Policy: scripts only from this app's own files (app/static, no inline scripts), no framing,
  forms only to this app. The templates
  use inline <style> only, so style-src allows inline styles and nothing else is loaded.
- Referrer-Policy no-referrer: URLs (which may hold filter text) are never sent elsewhere.
- Cache-Control no-store: pages with decrypted personal data are not kept in the browser cache.
- CrossSiteMiddleware: unsafe methods (POST, PUT, PATCH, DELETE) are refused with 403 when the browser says the
  request is cross-site. Sec-Fetch-Site must be absent, same-origin or none. Origin, when present, must name the request's own host.
  Exception: the app sends Referrer-Policy no-referrer, so browsers serialize Origin as the literal "null" on
  same-origin form POSTs. Origin "null" is accepted only when Sec-Fetch-Site is present (and same-origin or none);
  with no Sec-Fetch-Site it cannot be proven same-origin and is refused. Referer is ignored. Requests with neither header (curl, scripts, old
  clients) pass: they are not browser-driven cross-site requests, and the session cookie is still required.
"""
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Message, Receive, Scope, Send

HEADERS = {
    "content-security-policy": ("default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; img-src 'self'; "
                                "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"),
    "x-frame-options": "DENY",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "cache-control": "no-store",
}


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_headers(message: Message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {k.lower() for k, _ in headers}
                for name, value in HEADERS.items():
                    if name.encode() not in present:
                        headers.append((name.encode(), value.encode()))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)


UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _host_matches(url: str, host: str) -> bool:
    try:
        return bool(host) and urlsplit(url).netloc.lower() == host.lower()
    except ValueError:
        return False


def is_cross_site(method: str, headers: dict[str, str]) -> bool:
    if method.upper() not in UNSAFE_METHODS:
        return False
    site = headers.get("sec-fetch-site")
    if site is not None and site.strip().lower() not in ("same-origin", "none"):
        return True
    host = headers.get("host", "")
    origin = headers.get("origin")
    if origin is not None:
        if origin.strip().lower() == "null":
            # no-referrer makes browsers send "null" for same-origin form posts; trust it only with Sec-Fetch-Site
            return site is None
        return not _host_matches(origin, host)
    # Referer is not enforced (doc: Origin only). Browsers always send Origin on cross-site POST, and existing
    # tests post foreign Referers to prove the redirect target is sanitised.
    return False


class CrossSiteMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] == "http":
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
            if is_cross_site(scope["method"], headers):
                body = b"Cross-site request refused"
                await send({"type": "http.response.start", "status": 403,
                            "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                                        (b"content-length", str(len(body)).encode())]})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)
