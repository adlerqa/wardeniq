import time

from fastapi import Header

from shop.config import RATE_LIMIT_PER_MINUTE
from shop.errors import api_error

TOKENS = {}          # token -> {"id": ..., "kind": "customer" or "guest"}
_WINDOWS = {}        # token -> [window_start, count]


def current_user(authorization: str = Header(None)):
    """Read the bearer token, apply the per-token rate limit, return the caller."""
    if not authorization or not authorization.startswith("Bearer "):
        api_error(401, "unauthorized", "Please sign in.")
    token = authorization[len("Bearer "):]
    user = TOKENS.get(token)
    if user is None:
        api_error(401, "unauthorized", "Please sign in.")
    _count_request(token)
    return {**user, "token": token}


def _count_request(token):
    now = time.time()
    start, count = _WINDOWS.get(token, (now, 0))
    if now - start >= 60:
        start, count = now, 0
    count += 1
    _WINDOWS[token] = (start, count)
    if count > RATE_LIMIT_PER_MINUTE:
        wait = int(60 - (now - start)) + 1
        api_error(429, "rate_limited", "Too many requests.", headers={"Retry-After": str(wait)})


def is_customer(user):
    return user.get("kind") == "customer"
