# ShopLane Order and Payment API, version 2

| Field | Value |
|---|---|
| Document | API-ORD-002 |
| API version | 2 |
| Base path | /api/v2 |
| Format | JSON over HTTPS |
| Audience | Web and mobile engineers, QA, partner integrators |
| Status | Approved for build |

## 1. Introduction

This document describes version 2 of the ShopLane order and payment API. The website and the mobile apps use the same endpoints. Business rules such as limits, fees and time windows are described in the Checkout and Payment PRD and in the Returns and Refunds Policy. This document describes the requests, the responses, the status codes and the error codes. When the API and a business document seem to differ, the later document wins.

## 2. Conventions

- Every request and response body is JSON with the content type "application/json".
- Amounts are integers in cents of United States dollars, for example 4999 means $49.99. Field names that hold an amount end in "_cents".
- Times are ISO 8601 strings in UTC, for example "2026-11-10T14:30:00Z".
- Identifiers are strings. Do not assume a format, except for the order number, which is "SL-" followed by 8 digits.
- A field that is not described is not part of the contract and can be added later. A client must ignore fields it does not know.

## 3. Authentication and limits

Every request carries a header "Authorization: Bearer <token>". A signed-in customer uses a customer token. A guest customer uses a guest session token, which is created when the guest opens the cart. A request without a valid token gets 401 with the error code "unauthorized". An expired token is not valid.

A customer token gives access only to the orders and the cart of that customer. A guest token gives access only to the cart and the orders of that guest session.

Each token can make at most 60 requests per minute. The 61st request in the same minute gets 429 with the error code "rate_limited" and a "Retry-After" header that tells the client how many seconds to wait. The limit is counted per token and not per address.

Every error response has the body {"error": "<code>", "message": "<text for the customer>"}. The message is meant to be shown to the customer. The error code is meant for the program and never changes between releases.

## 4. Cart

### 4.1 Read the cart

GET /api/v2/cart
Returns the cart of the token.
200: returns {"items": [...], "item_subtotal_cents": <integer>, "discount_cents": <integer>, "total_cents": <integer>, "coupon": "<code or null>"}. Each item has sku, name, quantity, unit_price_cents and line_total_cents.
The cart is empty, with all amounts 0, when nothing was added. An empty cart is not an error.

### 4.2 Add an item

POST /api/v2/cart/items
Adds an item to the cart. Body: {"sku": "<string>", "quantity": <integer 1 to 10>}.
201: the item was added; the response returns the full cart with subtotal and total.
409 "cart_full": the cart already has 20 different line items.
422 "quantity_limit_exceeded": the resulting quantity of that item would be more than 10.
404 "sku_not_found": the SKU does not exist.
Adding a SKU that is already in the cart adds the quantity to the existing line item. The resulting quantity is the one that is checked against the limit.

### 4.3 Change a quantity

PATCH /api/v2/cart/items/{sku}
Sets the quantity of an item. Body: {"quantity": <integer 0 to 10>}.
200: returns the full cart. A quantity of 0 removes the line item.
422 "quantity_limit_exceeded": the quantity is more than 10.
404 "sku_not_found": the item is not in the cart.

### 4.4 Remove an item

DELETE /api/v2/cart/items/{sku}
Removes an item. 204 on success, 404 "sku_not_found" if the item is not in the cart.

### 4.5 Apply a coupon

POST /api/v2/cart/coupon
Applies a coupon. Body: {"code": "<string>"}.
200: the coupon was applied; the response returns the discount amount and the new total.
409 "coupon_already_applied": the cart already has a coupon.
422 "coupon_invalid": the code is unknown or expired.
422 "coupon_minimum_not_met": the item subtotal is below $25.00.
The code is matched without regard to case and after trimming spaces. A single-use code that the customer has already used also returns 422 "coupon_invalid".

### 4.6 Remove a coupon

DELETE /api/v2/cart/coupon
Removes the coupon. 204 on success. 404 "coupon_not_applied" if the cart has no coupon.

## 5. Addresses and shipping choices

### 5.1 Check an address

POST /api/v2/addresses/validate
Checks a shipping address. Body: {"name": "<string>", "line1": "<string>", "line2": "<string or empty>", "city": "<string>", "state": "<two letters>", "zip": "<string>"}.
200: returns {"valid": true, "suggestions": [...]}. The array of suggestions can be empty.
422 "address_invalid": a required field is missing, a line is longer than 60 characters, the ZIP code has a wrong format, or the state does not match the ZIP code. The response lists the names of the fields in "fields".
A client shows the suggestions to the customer. The customer can keep the address as typed.

### 5.2 List the shipping options

GET /api/v2/checkout/shipping-options?zip=<zip>&po_box=<true or false>
Returns the shipping methods that are possible for the address.
200: returns {"options": [{"method": "standard", "price_cents": 599, "estimate_days": "5-7"}, {"method": "express", "price_cents": 1499, "estimate_days": "2"}]}. Standard shipping has a price of 0 when the cart's item subtotal after the discount is $75.00 or more.
For an address with a PO box, only the standard method is returned.
422 "address_invalid": the ZIP code is not valid.

### 5.3 Estimate the tax

POST /api/v2/checkout/tax-estimate
Calculates the sales tax for the cart and an address. Body: {"zip": "<string>", "state": "<two letters>", "shipping_method": "standard" or "express"}.
200: returns {"tax_cents": <integer>, "total_cents": <integer>}.
The tax is 0 for Delaware, Montana, New Hampshire and Oregon. The tax is rounded to the cent for the whole order.

## 6. Checkout

POST /api/v2/checkout/reservations
Starts checkout and holds the stock of the cart items.
201: returns {"reservation_id": "<string>", "expires_at": "<ISO 8601 time>"}. The server sets expires_at according to the current stock hold policy.
409 "out_of_stock": at least one item has no stock left. The response lists the sku values.
422 "cart_empty": the cart has no items.
A token can have one active reservation. Calling the endpoint again replaces the earlier reservation and returns a new reservation_id and a new expires_at.

DELETE /api/v2/checkout/reservations/{reservation_id}
Releases the hold. 204 on success. 404 "reservation_not_found" if the reservation does not exist or has expired.

## 7. Orders

### 7.1 Place an order

POST /api/v2/orders
Places the order and takes the payment. The header "Idempotency-Key" is required. Body: {"reservation_id": "<string>", "payment_token": "<string>", "shipping_method": "standard" or "express", "expected_total_cents": <integer>}.
201: the order was created with the status "paid". The response returns the order_id, the order_number and the total.
400 "idempotency_key_missing": the header is missing.
402 "card_declined": the payment provider declined the card. The order is created with the status "pending_payment".
402 "authentication_failed": the 3-D Secure check was abandoned or failed. The order is created with the status "pending_payment".
409 "reservation_expired": the stock hold has expired.
409 "total_changed": the total is not equal to expected_total_cents. The response returns the new total in "total_cents", and no payment is taken.
422 "shipping_method_unavailable": express was requested for an address with a PO box.
429 "checkout_locked": the token had 3 failed payment attempts on the same order. The response has a "Retry-After" header of 900 seconds.
Sending the same request again with the same Idempotency-Key returns the original response and creates no second order and no second charge.
An Idempotency-Key is remembered for 24 hours. Using the same key with a different body returns 422 "idempotency_key_reused".

### 7.2 List the orders

GET /api/v2/orders?limit=<integer>&cursor=<string>
Lists the orders of the token, newest first.
200: returns {"orders": [...], "next_cursor": "<string or null>"}. The limit is 20 when it is not given. The next_cursor is null on the last page.
422 "limit_out_of_range": the limit is less than 1 or more than 100.

### 7.3 Read an order

GET /api/v2/orders/{order_id}
200: returns the order with these fields: order_id, order_number, status, items, subtotal, discount, shipping, tax, total.
The status is one of: pending_payment, paid, packed, shipped, delivered, cancelled, refunded.
404 "order_not_found": the order does not exist.
403 "forbidden": the order belongs to another customer.

### 7.4 Read the tracking

GET /api/v2/orders/{order_id}/tracking
200: returns {"carrier": "<string>", "tracking_number": "<string>", "shipped_at": "<time>"}.
409 "not_shipped": the status is pending_payment, paid or packed.
404 "order_not_found" and 403 "forbidden" as for reading an order.

### 7.5 Cancel an order

POST /api/v2/orders/{order_id}/cancel
Cancels an order. Allowed only when the status is pending_payment, paid or packed.
200: the status becomes "cancelled".
409 "order_not_cancellable": the status is shipped, delivered, cancelled or refunded.
A cancelled order is refunded as described in the returns policy. The cancel call does not wait for the refund.

## 8. Returns

POST /api/v2/orders/{order_id}/returns
Requests a return. Body: {"items": [{"sku": "<string>", "quantity": <integer>}], "reason": "<string>"}.
201: the return request was created with the status "requested".
422 "return_window_closed": more than 30 days have passed since the order was delivered.
409 "order_not_delivered": the order has not been delivered yet.
422 "item_not_returnable": at least one item is final sale.
422 "quantity_exceeds_order": the quantity is more than the quantity in the order, taking earlier returns into account.

GET /api/v2/orders/{order_id}/returns/{return_id}
200: returns the return with its status. The status is one of: requested, approved, rejected, received, refunded.
404 "return_not_found": the return does not exist for this order.

## 9. Saved cards

These endpoints are available to signed-in customers only. A guest token gets 403 "forbidden".

GET /api/v2/customers/me/cards
200: returns the saved cards. A card has card_id, brand, last4, exp_month, exp_year and expired. The full card number is never returned.

POST /api/v2/customers/me/cards
Saves a card. Body: {"payment_token": "<string>"}.
201: the card was saved.
409 "card_limit_reached": the customer already has the maximum number of saved cards.

DELETE /api/v2/customers/me/cards/{card_id}
Removes a saved card. 204 on success. 404 "card_not_found" if the card does not exist.

## 10. Guest order lookup

GET /api/v2/guest/orders/{lookup_token}
Returns the order of a guest who has the lookup link from the confirmation email. The request does not need an authorization header.
200: returns the same fields as reading an order.
404 "order_not_found": the token is unknown.
410 "lookup_link_expired": the link is no longer valid. The validity period of a link is set by the guest lookup policy.

## 11. Webhooks

ShopLane sends events to a URL that the partner has registered. Events are sent as POST requests with a JSON body {"event": "<name>", "created_at": "<time>", "data": {...}}.

The events are: order.paid, order.shipped, order.delivered, order.cancelled, return.requested and refund.issued.

Each request has a header "X-ShopLane-Signature" that holds the HMAC-SHA256 of the raw body, written in hexadecimal, using the partner's secret. A receiver that cannot confirm the signature must reject the request.

A receiver answers with any 2xx status to confirm an event. Another answer, or no answer within 10 seconds, is a failure. After a failure ShopLane tries again, up to 6 attempts in all: at once, then after 1, 5, 30, 120 and 720 minutes. An event that failed 6 times is dropped and appears in the partner dashboard.

An event can be delivered more than once. Receivers use the event identifier in "data.event_id" to ignore duplicates.

## 12. Errors

| Status | Error code | When |
|---|---|---|
| 400 | idempotency_key_missing | The Idempotency-Key header is missing. |
| 401 | unauthorized | The token is missing, expired or invalid. |
| 402 | card_declined | The card was declined. |
| 402 | authentication_failed | The 3-D Secure check failed. |
| 403 | forbidden | The resource belongs to another customer, or a guest used a customer-only endpoint. |
| 404 | order_not_found | The order does not exist. |
| 404 | sku_not_found | The SKU does not exist or is not in the cart. |
| 409 | cart_full | The cart has 20 different line items. |
| 409 | coupon_already_applied | The cart already has a coupon. |
| 409 | out_of_stock | An item has no stock left. |
| 409 | reservation_expired | The stock hold has expired. |
| 409 | total_changed | The total changed since the customer saw it. |
| 409 | order_not_cancellable | The order cannot be cancelled in its status. |
| 409 | order_not_delivered | The order has not been delivered. |
| 409 | not_shipped | The order has no tracking yet. |
| 409 | card_limit_reached | The customer has the maximum number of saved cards. |
| 410 | lookup_link_expired | The guest lookup link expired. |
| 422 | quantity_limit_exceeded | The quantity is more than 10. |
| 422 | coupon_invalid | The coupon is unknown, expired or already used. |
| 422 | coupon_minimum_not_met | The item subtotal is below $25.00. |
| 422 | address_invalid | The address is not valid. |
| 422 | shipping_method_unavailable | Express with a PO box. |
| 422 | return_window_closed | More than 30 days since delivery. |
| 422 | idempotency_key_reused | The key was used with a different body. |
| 429 | rate_limited | More than 60 requests in a minute. |
| 429 | checkout_locked | 3 failed payment attempts. |

## 13. Versioning

Version 1 of the API is deprecated. It stays available for old mobile apps until 31 March 2027 and then returns 410. Version 1 responses carry the header "Deprecation: true". New features are added to version 2 only. A change that breaks the contract of version 2 is made only in version 3.

## 14. Compatibility notes for engineers

- The mobile app sends the Idempotency-Key as a new random value for each press of Place order, and again with the same value when it retries after a network error.
- The website calls the shipping options endpoint again whenever the address changes, and the tax estimate again whenever the shipping method changes.
- A client must not compute the tax or the shipping price itself. It shows what the API returns.
- A client treats an unknown error code as a general failure and shows the message from the response.

## 15. Examples

The examples show typical requests and answers. Values are made up.

### 15.1 Add an item to the cart

Request:

    POST /api/v2/cart/items
    Authorization: Bearer <token>
    Content-Type: application/json

    {"sku": "LAMP-01", "quantity": 2}

Answer, 201:

    {"items": [{"sku": "LAMP-01", "name": "Desk lamp", "quantity": 2, "unit_price_cents": 4000, "line_total_cents": 8000}],
     "item_subtotal_cents": 8000, "discount_cents": 0, "total_cents": 8000, "coupon": null}

### 15.2 Quantity above the limit

Request:

    PATCH /api/v2/cart/items/LAMP-01
    {"quantity": 11}

Answer, 422:

    {"error": "quantity_limit_exceeded", "message": "You can buy up to 10 of each item."}

### 15.3 A coupon below the minimum

Request:

    POST /api/v2/cart/coupon
    {"code": "SAVE10"}

Answer, 422, when the item subtotal is $20.00:

    {"error": "coupon_minimum_not_met", "message": "Add $5.00 more to use this code."}

### 15.4 Place an order

Request:

    POST /api/v2/orders
    Authorization: Bearer <token>
    Idempotency-Key: 6f1c2f0e-6c4b-4a43-9f7a-2d7a3d1b9a10
    Content-Type: application/json

    {"reservation_id": "rsv_91", "payment_token": "tok_visa_ok", "shipping_method": "standard", "expected_total_cents": 9720}

Answer, 201:

    {"order_id": "ord_5531", "order_number": "SL-00004821", "status": "paid", "total_cents": 9720}

### 15.5 The card is declined

Answer, 402:

    {"error": "card_declined", "message": "Your card was declined."}

The order exists with the status "pending_payment". The client keeps the Idempotency-Key only for a retry of the same request. A new attempt with another card uses a new key.

### 15.6 The total changed

Answer, 409:

    {"error": "total_changed", "message": "The total changed to $98.10. Please confirm to continue.", "total_cents": 9810}

No payment is taken. The client shows the new total and, after the customer confirms, sends a new request with the new expected_total_cents and a new Idempotency-Key.

### 15.7 A list with a cursor

Request:

    GET /api/v2/orders?limit=2

Answer, 200:

    {"orders": [{"order_id": "ord_5531", "order_number": "SL-00004821", "status": "paid"}, {"order_id": "ord_5400", "order_number": "SL-00004790", "status": "delivered"}],
     "next_cursor": "c_7aa9"}

The next page is requested with the cursor:

    GET /api/v2/orders?limit=2&cursor=c_7aa9

## 16. Field reference

### 16.1 The order object

| Field | Type | Notes |
|---|---|---|
| order_id | string | Opaque identifier |
| order_number | string | "SL-" and 8 digits |
| status | string | pending_payment, paid, packed, shipped, delivered, cancelled, refunded |
| items | array | Each item has sku, name, quantity, unit_price_cents and line_total_cents |
| subtotal | integer | Cents, before any discount |
| discount | integer | Cents, 0 when there is no coupon |
| shipping | integer | Cents, 0 for free Standard shipping |
| tax | integer | Cents, 0 for Delaware, Montana, New Hampshire and Oregon |
| total | integer | subtotal minus discount plus shipping plus tax |
| review_hold | boolean | True for an order marked for review. Not returned to customers. |

### 16.2 The return object

| Field | Type | Notes |
|---|---|---|
| return_id | string | Opaque identifier |
| order_id | string | The order of the return |
| status | string | requested, approved, rejected, received, refunded |
| items | array | sku and quantity |
| reason | string | Up to 500 characters |
| label_url | string | Present only when the status is approved |

### 16.3 Header reference

| Header | Used in | Notes |
|---|---|---|
| Authorization | Every request except the guest lookup | Bearer token |
| Idempotency-Key | POST /api/v2/orders | A value of 8 to 64 characters |
| Retry-After | 429 answers | Seconds to wait. 900 for checkout_locked |
| Deprecation | Version 1 answers | The value is "true" |
| X-ShopLane-Signature | Webhook requests | HMAC-SHA256 of the body in hexadecimal |

## 17. Order status transitions

The server changes the status. A client never sets a status.

| From | To | Caused by |
|---|---|---|
| pending_payment | paid | A successful payment |
| pending_payment | cancelled | A cancel call, or 24 hours without payment |
| paid | packed | The warehouse |
| paid | cancelled | A cancel call |
| packed | shipped | The warehouse |
| packed | cancelled | A cancel call |
| shipped | delivered | The carrier |
| delivered | refunded | The refund of the whole order after a return |
| cancelled | refunded | The refund of a paid order that was cancelled |

No other change is allowed. A cancel call for a status that has no transition to cancelled gets 409 "order_not_cancellable".

## 18. Placing an order: the sequence

1. The client reads the cart and shows the totals.
2. The client calls the shipping options for the address, and then the tax estimate for the chosen method.
3. The client calls POST /api/v2/checkout/reservations. The answer has the reservation_id and expires_at.
4. The client collects the card in the provider's hosted fields and receives a payment_token.
5. The client calls POST /api/v2/orders with a new Idempotency-Key and with the expected_total_cents that the customer saw.
6. The server checks the token, the key, the reservation and the total, in this order. The first check that fails decides the answer.
7. The server takes the payment. On success it creates the order with the status "paid", reduces the stock, releases the reservation and sends the confirmation email within 2 minutes.
8. The server answers 201.

If the client does not receive an answer, it sends the same request again with the same Idempotency-Key.

The order of the checks in step 6 matters: a request with a missing key gets 400 before the reservation is looked at, and an expired reservation gets 409 before the payment is tried.

## 19. Webhook payloads

### 19.1 order.paid

    {"event": "order.paid", "created_at": "2026-11-10T14:30:05Z",
     "data": {"event_id": "evt_1", "order_id": "ord_5531", "order_number": "SL-00004821", "total_cents": 9720}}

### 19.2 order.shipped

    {"event": "order.shipped", "created_at": "2026-11-11T09:00:00Z",
     "data": {"event_id": "evt_2", "order_id": "ord_5531", "carrier": "ExampleCarrier", "tracking_number": "1Z999"}}

### 19.3 refund.issued

    {"event": "refund.issued", "created_at": "2026-11-20T10:00:00Z",
     "data": {"event_id": "evt_3", "order_id": "ord_5531", "amount_cents": 2901, "method": "card"}}

The amount of a refund.issued event is the amount of the refund and not the amount of the order.

## 20. Non-functional notes

- The API is served over TLS 1.2 or higher. A request over plain HTTP is refused.
- The 95th percentile of the answer time is under 300 milliseconds for reads and under 1,500 milliseconds for placing an order, without the time of the payment provider.
- A request body larger than 100 kilobytes is refused with 413.
- The API is available 99.9% of each month, like the checkout.
- Cross-origin calls from the browser are allowed only from the ShopLane website domains.

## 21. Change log

| Date | Change |
|---|---|
| 2026-08-20 | First version of version 2 with the cart and orders |
| 2026-09-10 | Added returns, saved cards and the guest lookup |
| 2026-09-29 | Added webhooks and the cursor list of orders |
| 2026-10-14 | Added the total_changed check and checkout_locked |

## 22. Questions and answers for integrators

**Can I send the same Idempotency-Key for two different orders?** No. The second request with a different body gets 422 "idempotency_key_reused".

**How long is a reservation valid?** The answer of the reservation call has the exact time in expires_at. A client must not assume a length.

**What does a client do on 429?** It waits for the number of seconds in the Retry-After header and then sends the request again. A client must not retry at once.

**Can a guest call the cards endpoints?** No. A guest gets 403 "forbidden".

**Is an order created when the card is declined?** Yes, with the status "pending_payment". A later successful attempt for the same reservation moves it to "paid".
