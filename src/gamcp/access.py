from contextvars import ContextVar
from urllib.parse import urlsplit

import anyio
import jwt
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send


actor: ContextVar[str] = ContextVar("gamcp_actor", default="local-stdio")


class CloudflareAccess:
    """Verify the signed user assertion Cloudflare forwards to the MCP origin."""

    def __init__(self, app: ASGIApp, *, issuer: str, audience: str, email: str):
        url = urlsplit(issuer)
        if (
            url.scheme != "https"
            or not url.hostname
            or not url.hostname.endswith(".cloudflareaccess.com")
            or issuer != f"https://{url.hostname}"
            or not audience
            or "@" not in email
        ):
            raise ValueError("A Cloudflare Access issuer, audience and user email are required")
        self.app = app
        self.issuer = issuer
        self.audience = audience
        self.email = email.casefold()
        self.keys = jwt.PyJWKClient(f"{issuer}/cdn-cgi/access/certs", timeout=5)

    def _identity(self, assertion: str) -> str:
        header = jwt.get_unverified_header(assertion)
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            raise jwt.InvalidTokenError("Invalid assertion header")
        key = self.keys.get_signing_key_from_jwt(assertion)
        claims = jwt.decode(
            assertion,
            key.key,
            algorithms=["RS256"],
            audience=self.audience,
            issuer=self.issuer,
            options={"require": ["exp", "iat", "aud", "iss", "sub", "email"]},
        )
        email = claims["email"]
        if claims.get("type") != "app" or not isinstance(email, str) or email.casefold() != self.email:
            raise jwt.InvalidTokenError("Identity is not authorized")
        return self.email

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        assertions = Headers(scope=scope).getlist("cf-access-jwt-assertion")
        if len(assertions) != 1 or len(assertions[0]) > 16384:
            await PlainTextResponse("Cloudflare Access sign-in required", status_code=401)(scope, receive, send)
            return
        try:
            email = await anyio.to_thread.run_sync(self._identity, assertions[0])
        except jwt.PyJWTError:
            await PlainTextResponse("Access assertion rejected", status_code=401)(scope, receive, send)
            return
        context = actor.set(email)
        try:
            await self.app(scope, receive, send)
        finally:
            actor.reset(context)
