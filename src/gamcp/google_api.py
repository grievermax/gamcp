import json
import logging
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.parse import quote

import httpx
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from mcp.server.fastmcp.exceptions import ToolError


AUTH = "https://www.googleapis.com/auth/"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
IDENTITY_SCOPES = {"openid", AUTH + "userinfo.email", AUTH + "userinfo.profile"}
REPORT_SCOPES = frozenset(AUTH + f"admin.reports.{name}.readonly" for name in ("audit", "usage"))
WRITE_SCOPES = frozenset(
    AUTH + f"admin.directory.{name}" for name in ("user", "group", "orgunit", "domain", "customer.readonly")
)
DIRECTORY_SCOPES = frozenset(
    AUTH + f"admin.directory.{name}.readonly" for name in ("user", "group", "orgunit", "domain", "customer")
)
AUDIT = logging.getLogger("gamcp.audit")
MAX_RESPONSE = 512 * 1024


def segment(value: str) -> str:
    if not value or value in {".", ".."}:
        raise ToolError("A valid resource identifier is required")
    return quote(value, safe="")


class GoogleRejected(ToolError):
    """An explicit provider response rejected the operation before it was applied."""


class AdminAPI:
    """Use a single GAM OAuth profile for requests to Google's fixed Admin SDK origin."""

    def __init__(self, profile: Path | str, scopes: frozenset[str]):
        self.profile = Path(profile) / "oauth2.txt"
        self.scopes = scopes
        self.lock = Lock()
        self.credentials: Credentials | None = None

    def _token(self) -> str:
        with self.lock:
            if self.credentials is not None and self.credentials.valid:
                return self.credentials.token
            try:
                info = json.loads(self.profile.read_text())
                requested = set(info["scopes"])
                if not self.scopes <= requested <= self.scopes | IDENTITY_SCOPES:
                    raise ToolError("The GAM profile has unexpected Google OAuth scopes")
                credentials = Credentials(
                    token=None,
                    refresh_token=info["refresh_token"],
                    token_uri=GOOGLE_TOKEN_ENDPOINT,
                    client_id=info["client_id"],
                    client_secret=info["client_secret"],
                    scopes=sorted(requested),
                )
                credentials.refresh(Request())
                granted = credentials.granted_scopes
                if granted is not None and not self.scopes <= set(granted) <= self.scopes | IDENTITY_SCOPES:
                    raise ToolError("Google returned unexpected OAuth scopes")
                self.credentials = credentials
                return credentials.token
            except (OSError, ValueError, KeyError, GoogleAuthError) as error:
                raise ToolError("Google OAuth profile is unavailable or needs authorization") from error

    def request(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            with httpx.stream(
                method,
                f"https://admin.googleapis.com/admin/{path}",
                params={key: value for key, value in (query or {}).items() if value is not None},
                json=body,
                headers={"Authorization": f"Bearer {self._token()}"},
                timeout=25,
            ) as response:
                if response.status_code in {400, 401, 403, 404, 405, 409, 412, 422}:
                    raise GoogleRejected(f"Google Admin SDK rejected the request with HTTP {response.status_code}")
                if not response.is_success:
                    raise ToolError(f"Google Admin SDK returned HTTP {response.status_code}")
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > MAX_RESPONSE:
                        raise ToolError("The Google response is too large. Request fewer rows or fields.")
                return json.loads(data) if data else {}
        except (httpx.RequestError, ValueError) as error:
            raise ToolError("The Google Admin SDK request did not return a usable response") from error
