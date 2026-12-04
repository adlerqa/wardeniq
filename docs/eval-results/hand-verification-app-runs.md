# Hand check of the real-app generation runs (2026-11-26)

Every case the deterministic checker marked with a HARD flag (invented endpoint, wrong status, invented
role, invented number) was read against the four documents. The facts used (all from
`examples/ecommerce-benchmark/02-order-payment-api-spec.md` unless noted):

- `POST /addresses/validate` answers 200, `POST /checkout/tax-estimate` answers 200, `POST /orders/{id}/cancel` answers 200 (none answers 201).
- `GET /checkout/shipping-options?zip=` is a GET only. There is no POST.
- Returns: `POST /orders/{id}/returns` and `GET /orders/{id}/returns/{return_id}`. There is no POST on `{return_id}`.
- `GET /orders/{id}/tracking` answers 200, 409 `not_shipped`, 404, 403. It never answers 422.
- Cart full is 409 `cart_full`; no endpoint in the spec answers 500 as an expected result.
- `DELETE /cart/coupon` is the removal call (204), not the call that applies a coupon.
- The roles are customer, guest and support agent only (no "host").
- The $1,500 fraud review hold is a property of the order (`review_hold`, not shown to customers). The coupon endpoint does not set it.

| Model (real app run) | Cases | Hard-flagged | Genuine hallucination | False alarm of the checker |
|---|---|---|---|---|
| qwen2.5:3b | 50 | 9 | 9 | 0 |
| qwen2.5:7b | 38 | 9 | 9 (3 hedge "409 or 500", which still allows an outcome the spec never gives) | 0 |
| qwen3:4b-instruct-2507 | 49 | 2 | 2 | 0 |
| granite3.3:8b | 51 | 4 | 3 | 1 |

The one false alarm (granite, "GET /api/v2/cart" case): the checker flagged 201 as wrong because the case wrote
the path as `/cart/items` without the `/api/v2` prefix, so it could not match the endpoint. The status 201 itself
is right for `POST /cart/items`. The case is still defective (its title says GET cart, its steps POST an item), so it
is counted as a quality flag (title mismatch), not as an invented fact.

## Quality problems that are not hallucination but make a case useless

The checker also marks cases that state nothing: a step that only says "The request can be executed" (placeholder),
steps that do not match the title, and cases that repeat an earlier one. These are separate from hallucination, and they
change what "4% hallucinated" means: a placeholder case asserts almost nothing, so it cannot be wrong, and it is also not worth having.

| Model | Placeholder cases | Title and steps do not match | Repeats | Clean (no flag of any kind) |
|---|---|---|---|---|
| qwen2.5:3b | 0 | 12 | 7 | 32 of 50 (64%) |
| qwen2.5:7b | 12 | 7 | 1 | 18 of 38 (47%) |
| qwen3:4b-instruct-2507 | 14 | 5 | 2 | 32 of 49 (65%) |
| granite3.3:8b | 30 | 8 | 2 | 18 of 51 (35%) |

Reading the two tables together: qwen3:4b-instruct has the fewest invented facts and also a high share of clean cases.
Granite makes few invented facts, but more than half of its cases are the same empty "valid request" template, so its low
hallucination number overstates its usefulness. These are single runs, so differences of a few cases are not reliable.

## What was not checked by hand

Cases the checker did not flag were not each read. The checker finds invented endpoints, statuses, roles and numbers; it
cannot find a case whose expected result is plausible but wrong in a way that needs a business reading. The hard-flag
numbers are therefore a floor on hallucination, and the earlier hand check of the offline runs
(`hand-verification-generation.md`) is consistent with that: every hard flag was genuine, and the true rate was higher.
