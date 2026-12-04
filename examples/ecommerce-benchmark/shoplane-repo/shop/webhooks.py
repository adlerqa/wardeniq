import hashlib
import hmac
import json

import httpx


def sign(secret, body_bytes):
    return hmac.new(secret.encode(), body_bytes, hashlib.sha256).hexdigest()


def deliver(partner, event, data):
    """Send one event to a partner's registered URL, signed with the partner's secret."""
    body = json.dumps({"event": event, "data": data}).encode()
    headers = {"Content-Type": "application/json",
               "X-ShopLane-Signature": sign(partner["secret"], body)}
    response = httpx.post(partner["url"], content=body, headers=headers, timeout=10)
    return response.status_code
