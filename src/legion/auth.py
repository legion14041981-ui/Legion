"""JWT Authentication and RBAC Authorization for Legion MCP Server.

Addresses issue #55 [SECURITY-C3]: Authentication & Authorization.
Adds JWT-based authentication and Role-Based Access Control to protect
API endpoints from unauthorized access.

Components:
- JWT token generation and verification
- Role-based permissions (admin, operator, viewer)
- Dependency injection for protected endpoints
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

try:
    from legion.fast_json import dumps as fast_dumps, loads as fast_loads
except ImportError:  # pragma: no cover
    import json as fast_dumps  # type: ignore
    import json as fast_loads  # type: ignore

logger = logging.getLogger(__name__)


class Role(str, Enum):
    """User roles with decreasing privilege levels."""
    ADMIN = "admin"
    OPERATOR = "operator"
    VIEWER = "viewer"


# Role hierarchy: higher index = more privileges
ROLE_HIERARCHY: Dict[Role, int] = {
    Role.VIEWER: 0,
    Role.OPERATOR: 1,
    Role.ADMIN: 2,
}

# Permissions required for each tool category
TOOL_PERMISSIONS: Dict[str, List[Role]] = {
    # Read-only operations - viewer can access
    "list_tools": [Role.VIEWER, Role.OPERATOR, Role.ADMIN],
    "list_resources": [Role.VIEWER, Role.OPERATOR, Role.ADMIN],
    "read_resource": [Role.VIEWER, Role.OPERATOR, Role.ADMIN],
    # Write operations - operator and admin only
    "call_tool": [Role.OPERATOR, Role.ADMIN],
    "register_tool": [Role.ADMIN],
    "register_resource": [Role.ADMIN],
    # Administrative - admin only
    "shutdown": [Role.ADMIN],
    "config_change": [Role.ADMIN],
}


@dataclass
class TokenData:
    """Decoded JWT token payload."""
    sub: str  # subject (user ID)
    role: Role
    exp: float  # expiration timestamp
    iat: float  # issued at timestamp
    scopes: List[str] = field(default_factory=list)


@dataclass
class User:
    """Authenticated user with role and permissions."""
    id: str
    role: Role
    scopes: List[str] = field(default_factory=list)

    def has_permission(self, required_roles: List[Role]) -> bool:
        """Check if user has any of the required roles."""
        return any(ROLE_HIERARCHY[self.role] >= ROLE_HIERARCHY[r] for r in required_roles)


class AuthManager:
    """Manages JWT authentication and RBAC authorization."""

    def __init__(self, secret_key: str, algorithm: str = "HS256", token_ttl: int = 3600):
        """Initialize auth manager.
        
        Args:
            secret_key: Secret key for JWT signing
            algorithm: JWT algorithm (HS256)
            token_ttl: Token time-to-live in seconds
        """
        self.secret_key = secret_key
        self.algorithm = algorithm
        self.token_ttl = token_ttl
        self._blacklisted_tokens: set = set()

    def generate_token(self, user_id: str, role: Role, scopes: Optional[List[str]] = None) -> str:
        """Generate a JWT token for a user.
        
        Args:
            user_id: Unique user identifier
            role: User role
            scopes: Additional permission scopes
            
        Returns:
            Encoded JWT token string
        """
        import base64
        import hmac
        import hashlib

        header = {"alg": self.algorithm, "typ": "JWT"}
        payload = {
            "sub": user_id,
            "role": role.value,
            "exp": time.time() + self.token_ttl,
            "iat": time.time(),
            "scopes": scopes or [],
        }

        def b64url(data: bytes) -> str:
            return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

        header_b64 = b64url(json.dumps(header, separators=(",", ":")).encode())
        payload_b64 = b64url(json.dumps(payload, separators=(",", ":")).encode())
        signing_input = f"{header_b64}.{payload_b64}".encode()
        signature = hmac.new(
            self.secret_key.encode(), signing_input, hashlib.sha256
        ).digest()
        signature_b64 = b64url(signature)

        return f"{header_b64}.{payload_b64}.{signature_b64}"

    def verify_token(self, token: str) -> Optional[TokenData]:
        """Verify and decode a JWT token.
        
        Args:
            token: JWT token string
            
        Returns:
            TokenData if valid, None otherwise
        """
        import base64
        import hmac
        import hashlib

        if token in self._blacklisted_tokens:
            return None

        try:
            parts = token.split(".")
            if len(parts) != 3:
                return None

            header_b64, payload_b64, signature_b64 = parts
            signing_input = f"{header_b64}.{payload_b64}".encode()

            # Add padding for base64 decode
            def b64url_decode(data: str) -> bytes:
                padding = 4 - len(data) % 4
                data += "=" * padding
                return base64.urlsafe_b64decode(data)

            expected_signature = hmac.new(
                self.secret_key.encode(), signing_input, hashlib.sha256
            ).digest()
            expected_b64 = base64.urlsafe_b64encode(expected_signature).rstrip(b"=").decode("ascii")

            if not hmac.compare_digest(signature_b64, expected_b64):
                return None

            payload = json.loads(b64url_decode(payload_b64))

            if payload.get("exp", 0) < time.time():
                return None

            return TokenData(
                sub=payload["sub"],
                role=Role(payload["role"]),
                exp=payload["exp"],
                iat=payload["iat"],
                scopes=payload.get("scopes", []),
            )
        except Exception as e:
            logger.warning(f"Token verification failed: {e}")
            return None

    def blacklist_token(self, token: str) -> None:
        """Add a token to the blacklist (logout)."""
        self._blacklisted_tokens.add(token)

    def get_user(self, token_data: TokenData) -> User:
        """Convert TokenData to User object."""
        return User(
            id=token_data.sub,
            role=token_data.role,
            scopes=token_data.scopes,
        )


def require_auth(
    required_roles: List[Role],
) -> Callable[[Callable], Callable]:
    """Decorator to require authentication and authorization for a handler.
    
    Args:
        required_roles: List of roles allowed to access the handler
        
    Returns:
        Decorated handler function
    """

    def decorator(handler: Callable) -> Callable:
        async def wrapper(*args, **kwargs):
            # Extract token from kwargs or first arg
            token = kwargs.pop("token", None) or kwargs.pop("authorization", None)
            auth_manager = kwargs.pop("auth_manager", None)

            if not token:
                raise PermissionError("Authentication required: missing token")

            if not auth_manager:
                raise PermissionError("Authentication required: auth manager not configured")

            token_data = auth_manager.verify_token(token)
            if not token_data:
                raise PermissionError("Authentication required: invalid or expired token")

            user = auth_manager.get_user(token_data)
            if not user.has_permission(required_roles):
                raise PermissionError(
                    f"Authorization required: role '{user.role.value}' "
                    f"insufficient for required roles: {[r.value for r in required_roles]}"
                )

            # Inject authenticated user into kwargs
            kwargs["current_user"] = user
            return await handler(*args, **kwargs)

        return wrapper

    return decorator


__all__ = [
    "Role",
    "TokenData",
    "User",
    "AuthManager",
    "require_auth",
    "ROLE_HIERARCHY",
    "TOOL_PERMISSIONS",
]
