"""Rate Limiting for Legion MCP Server and API endpoints.

Addresses issue #58 [SECURITY-C6]: Rate Limiting Missing.
Implements token bucket algorithm for rate limiting to prevent
DDoS and brute force attacks.

Components:
- Token bucket rate limiter
- Middleware for MCP server protection
- Per-client rate limiting
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)


@dataclass
class TokenBucket:
    """Token bucket for rate limiting a single client."""
    capacity: int
    refill_rate: float  # tokens per second
    tokens: float = field(init=False)
    last_refill: float = field(init=False)

    def __post_init__(self):
        self.tokens = float(self.capacity)
        self.last_refill = time.monotonic()

    def _refill(self) -> None:
        """Refill tokens based on elapsed time."""
        now = time.monotonic()
        elapsed = now - self.last_refill
        self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_rate)
        self.last_refill = now

    def consume(self, tokens: int = 1) -> bool:
        """Try to consume tokens from the bucket.
        
        Args:
            tokens: Number of tokens to consume
            
        Returns:
            True if tokens were consumed, False if rate limited
        """
        self._refill()
        if self.tokens >= tokens:
            self.tokens -= tokens
            return True
        return False

    def available(self) -> float:
        """Return current available tokens."""
        self._refill()
        return self.tokens


class RateLimiter:
    """Rate limiter with per-client token buckets."""

    def __init__(
        self,
        default_capacity: int = 100,
        default_refill_rate: float = 10.0,
    ):
        """Initialize rate limiter.
        
        Args:
            default_capacity: Default bucket capacity (max burst)
            default_refill_rate: Default refill rate (tokens per second)
        """
        self.default_capacity = default_capacity
        self.default_refill_rate = default_refill_rate
        self._buckets: Dict[str, TokenBucket] = {}
        self._lock = asyncio.Lock()

    async def is_allowed(self, client_id: str, tokens: int = 1) -> bool:
        """Check if a request from client_id is allowed.
        
        Args:
            client_id: Unique client identifier (e.g., IP address, user ID)
            tokens: Number of tokens to consume
            
        Returns:
            True if request is allowed, False if rate limited
        """
        async with self._lock:
            if client_id not in self._buckets:
                self._buckets[client_id] = TokenBucket(
                    capacity=self.default_capacity,
                    refill_rate=self.default_refill_rate,
                )
            bucket = self._buckets[client_id]
            return bucket.consume(tokens)

    def get_remaining(self, client_id: str) -> float:
        """Get remaining tokens for a client."""
        if client_id not in self._buckets:
            return float(self.default_capacity)
        return self._buckets[client_id].available()

    def reset(self, client_id: str) -> None:
        """Reset rate limit for a client."""
        if client_id in self._buckets:
            del self._buckets[client_id]


def rate_limit_middleware(
    rate_limiter: RateLimiter,
    get_client_id: Callable[[Dict[str, Any]], str],
) -> Callable[[Callable], Callable]:
    """Decorator to add rate limiting to an async handler.
    
    Args:
        rate_limiter: RateLimiter instance
        get_client_id: Function to extract client ID from request context
        
    Returns:
        Decorated handler function
    """

    def decorator(handler: Callable) -> Callable:
        async def wrapper(*args, **kwargs):
            # Extract request context from kwargs
            request = kwargs.get("request") or kwargs.get("ctx") or {}
            client_id = get_client_id(request)

            allowed = await rate_limiter.is_allowed(client_id)
            if not allowed:
                remaining = rate_limiter.get_remaining(client_id)
                raise PermissionError(
                    f"Rate limit exceeded for client {client_id}. "
                    f"Try again in {remaining:.1f} seconds."
                )

            return await handler(*args, **kwargs)

        return wrapper

    return decorator


__all__ = [
    "TokenBucket",
    "RateLimiter",
    "rate_limit_middleware",
]
