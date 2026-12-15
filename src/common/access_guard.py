"""AccessGuard: reads the `cognito:groups` claim that API Gateway's Cognito
authoriser puts in the Lambda event, and decides what the caller may do (FR-13).

responders: read + change the threshold.   viewers: read only.   anyone else: nothing.
API Gateway has already rejected missing, malformed and expired tokens before
this runs; this is the second, authorisation, step.
"""
import json
import re
from dataclasses import dataclass

READ_GROUPS = frozenset({"responders", "viewers"})
WRITE_GROUPS = frozenset({"responders"})


class Unauthenticated(Exception):
    """No usable identity in the event (should not happen behind the authoriser)."""


class Forbidden(Exception):
    """Authenticated, but the groups do not allow this action."""


@dataclass(frozen=True)
class Identity:
    sub: str  # the Cognito subject id: never an email address
    groups: frozenset


def parse_groups(raw) -> frozenset:
    """Accept every shape the claim can arrive in. UNVERIFIED which one the REST
    API Cognito authoriser uses (a list, a bracketed 'a b' string, a comma
    list or a bare name), so all are handled. Tokens are matched exactly,
    never as substrings."""
    if raw is None:
        return frozenset()
    if isinstance(raw, (list, tuple, set, frozenset)):
        return frozenset(str(item).strip() for item in raw if str(item).strip())
    text = str(raw).strip()
    if text.startswith("["):
        try:
            loaded = json.loads(text)
            if isinstance(loaded, list):
                return frozenset(str(item).strip() for item in loaded if str(item).strip())
        except ValueError:
            pass
    return frozenset(token for token in re.split(r"[\s,\[\]\"']+", text) if token)


class AccessGuard:
    @staticmethod
    def identify(event: dict) -> Identity:
        claims = ((event.get("requestContext") or {}).get("authorizer") or {}).get("claims") or {}
        sub = claims.get("sub")
        if not isinstance(sub, str) or not sub:
            raise Unauthenticated("no sub claim")
        return Identity(sub=sub, groups=parse_groups(claims.get("cognito:groups")))

    def require(self, event: dict, action: str) -> Identity:
        """action is 'read' or 'write'. Raises Unauthenticated or Forbidden."""
        identity = self.identify(event)
        allowed = {"read": READ_GROUPS, "write": WRITE_GROUPS}[action]
        if not identity.groups & allowed:
            raise Forbidden(action)
        return identity
