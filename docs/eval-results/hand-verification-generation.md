# Hand check of every hard-flagged generated case (offline harness, corpus v2)

Method: for each case the automatic checker marked as a hard error (invented endpoint, wrong status code,
invented role, invented number), I read the case text and looked the claim up in the four documents
(`examples/ecommerce-benchmark/`). "Genuine" means the document contradicts or does not contain the claim.

Facts used: roles in the documents are customer, guest and support agent only ("host" and "admin" never appear);
POST /orders answers 201/400/402/409/422/429 (never 403); DELETE cart item, DELETE coupon, DELETE reservation and
DELETE card answer 204; PATCH cart item answers 200; only GET exists on /orders/{id}/returns/{return_id};
no PATCH or DELETE exists on /orders/{id}; a missing reservation answers 404; the stock hold is 15 minutes (30 was replaced).

## qwen2.5:3b (8 flagged, 8 genuine)
- #28-#33 "Host/Admin/Guest receives ... when creating an order/return": the role "host" (and "admin") does not exist; #29 and #33 also expect a 403 that POST /orders never returns.
- #36 POST /orders/{id}/returns/{return_id}: that route only exists as GET.
- #37 PATCH /orders/{id}: no such endpoint.

## qwen2.5:7b (4 flagged, 4 genuine)
- #22 removing a coupon expects 200; the document says 204.
- #26 cancelling a non-existent reservation expects 409; the document says 404.
- #34 "Guest ... delete a saved card" actually calls GET /customers/me/cards as an authenticated user and expects 403: wrong.
- #41 "updates a cart item quantity" calls POST /cart/items (201) and expects 200 with the body of the order tracking endpoint: copy-paste error.

## gemma3:4b (6 flagged, 6 genuine)
- #8 "Reserved Stock Duration: 35 minutes": invented number (the document says 15).
- #26, #29 DELETE cart item expects 200; the document says 204.
- #28, #30 POST /orders expects 200; the document says 201.
- #31 DELETE /orders/{id}: no such endpoint (cancel is POST /orders/{id}/cancel).

Result: 18 of 18 hard flags confirmed as real errors; none was a false alarm. This says the flags are precise; it does
not say the unflagged cases are all correct (the checker cannot catch a wrong number in a sentence it has no rule for).
