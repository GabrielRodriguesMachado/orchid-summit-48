from collections.abc import Callable
from typing import Annotated

from fastapi import Header, HTTPException

from app import auth
from app.common import Principal, Role


def require_role(*roles: Role) -> Callable[..., Principal]:
    def verify(authorization: Annotated[str | None, Header()] = None) -> Principal:
        scheme, _, token = (authorization or "").partition(" ")
        try:
            if scheme.lower() != "bearer" or not token.strip():
                raise auth.InvalidToken
            principal = auth.verify_token(token)
        except auth.InvalidToken:
            raise HTTPException(401, "Invalid or missing token", headers={"WWW-Authenticate": "Bearer"}) from None
        if principal.role not in roles:
            raise HTTPException(403, "Role not allowed")
        return principal

    return verify
