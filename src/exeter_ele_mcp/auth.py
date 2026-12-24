"""Who is asking, and which ELE / Panopto tokens act for them.

The server never holds an admin key. Every tool call runs with the calling student's own Moodle and
Panopto tokens, so the student sees exactly what they would see in a browser, and nothing more.

Two resolvers:

* `EnvTokenResolver` - local, single-user mode (stdio). Tokens come from ELE_TOKEN / PANOPTO_TOKEN.
* `SsoTokenResolver` - the university deployment (Streamable HTTP). The MCP client signs the student in
  with Microsoft Entra ID (OAuth 2.1, as the MCP spec requires for remote servers). The resolver maps the
  verified identity to that student's Moodle and Panopto tokens. This is the one piece only the
  university can build, because it needs admin-side token issuing; see PROPOSAL.md, "Authentication".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .config import Settings


@dataclass(frozen=True)
class UserTokens:
    moodle_token: str
    panopto_token: str | None = None
    timetable_ics_url: str | None = None  # the student's own timetable feed (a secret link)


class TokenResolver(Protocol):
    async def resolve(self) -> UserTokens:
        """Tokens for the user behind the current request. Raise PermissionError if there is none."""


class EnvTokenResolver:
    def __init__(self, settings: Settings):
        self._settings = settings

    async def resolve(self) -> UserTokens:
        if not self._settings.ele_token:
            raise PermissionError("No ELE token configured. Set ELE_TOKEN (see README).")
        s = self._settings
        return UserTokens(s.ele_token, s.panopto_token, s.timetable_ics_url)


class SsoTokenResolver:
    """University deployment: map the signed-in student (Entra ID subject / UPN) to their tokens.

    Suggested implementation, for the university's developers:
      1. `mcp.server.auth.middleware.auth_context.get_access_token()` gives the verified Entra token;
         its `claims` carry the student's UPN (e.g. ab123@exeter.ac.uk).
      2. Look up, or mint, that user's token for the dedicated read-only Moodle external service.
         Moodle can issue it server-side (a small local plugin calling
         `\\core_external\\util::generate_token_for_current_user` in an SSO-authenticated request, or
         `core_external\\util::generate_token(EXTERNAL_TOKEN_PERMANENT, $service, $userid, ...)` from an
         admin task with a short validity). Moodle keeps the token: this server must not store it.
      3. Same for Panopto: a "User Based Server Application" API client with Panopto's OAuth, or
         Panopto's identity-provider link to Moodle. Its refresh token goes back to the MCP client sealed inside
         the client's own refresh token, so it isn't stored here either (PROPOSAL.md, "Staying signed in").
    """

    async def resolve(self) -> UserTokens:  # pragma: no cover - deployment specific
        from mcp.server.auth.middleware.auth_context import get_access_token

        access = get_access_token()
        if access is None:
            raise PermissionError("Not signed in.")
        raise NotImplementedError(
            "SsoTokenResolver needs the university's token issuing; see PROPOSAL.md, 'Authentication'."
        )
