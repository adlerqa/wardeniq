# ShopLane Checkout and Payment: Product Requirements Document

| Field | Value |
|---|---|
| Document | PRD-CHK-042 |
| Release | 4.2 |
| Status | Approved for build |
| Owner | Checkout team |
| Reviewers | Payments, Warehouse, Support, Legal, QA |
| Related documents | Order and Payment API Specification (version 2), Returns and Refunds Policy, UX Acceptance Criteria and Meeting Notes |

## Revision history

| Version | Date | Author | Change |
|---|---|---|---|
| 0.1 | 2026-08-04 | Checkout team | First draft with cart and payment |
| 0.5 | 2026-08-25 | Checkout team | Added coupons, shipping and tax |
| 0.8 | 2026-09-15 | Checkout team | Added saved cards, guest order lookup and fraud review |
| 1.0 | 2026-09-29 | Checkout team | Approved for build |

## 1. Purpose

ShopLane is an online store that sells physical goods to customers in the United States. This document describes how a customer moves from a filled cart to a paid order, and how the order is tracked until it is delivered. Returns and refunds are described in a separate policy. The order and payment API is described in a separate API specification. Screen texts and interface rules are described in the UX acceptance criteria.

The document is written for the engineers who build the checkout, for the QA engineers who test it, for the support team who answer customers, and for the product managers who decide what is in or out of a release. Where two documents say different things, the document with the later date wins, and the meeting notes are the latest.

## 2. Background

In the previous release, 68% of the customers who started checkout did not finish it. Customer interviews and support tickets gave four main reasons: the customer could not tell the final price before paying, the cart emptied or changed without a warning, a declined card left the customer without a clear next step, and customers who paid twice because the page was slow had to wait days for a refund. This release is meant to fix these four problems without changing the catalogue, the search, or the sign-in.

The release also prepares the move to version 2 of the API. The mobile apps and the website will use the same version 2 endpoints, so that a rule is written once.

## 3. Goals and success measures

The goals of this release are listed here with the measures the product team will watch. The measures are not requirements for the build and are not tested by QA. They are given so the team understands why the rules below exist.

- Reduce the share of started checkouts that are abandoned from 68% to 60% within three months of the release.
- Reduce support tickets about double charges by 90%.
- Keep the median time from pressing Place order to seeing the confirmation page under 3 seconds.
- Keep the share of declined cards that end in a completed order after a retry above 35%.

## 4. Users and roles

| Role | Description |
|---|---|
| Guest | A visitor who has no account or has not signed in. A guest can fill a cart and check out. |
| Customer | A visitor who has signed in. A customer has saved addresses, saved cards and an order history. |
| Support agent | An employee who helps customers by phone or chat. A support agent can look up any order, cancel an order that has not shipped, and start a return on behalf of the customer. |
| Warehouse operator | An employee who packs and ships orders. A warehouse operator changes the status of an order to packed and shipped. |

Two personas guide the design. Maria is a customer who orders household goods twice a month from her phone, saves her card, and expects the cart to be there when she comes back. Tom is a guest who buys one electronic item as a gift, does not want an account, and wants to know when it will arrive.

## 5. Scope

### 5.1 In scope

The cart, the stock hold during checkout, coupons, shipping choices, sales tax, address checks, payment by card and by digital wallet, saved cards, guest checkout, the order confirmation, order status and tracking, order cancellation, and the notifications sent to the customer about an order.

### 5.2 Out of scope for this release

Gift cards, subscriptions and recurring orders, international shipping, store credit, and splitting one payment across two cards are not part of this release. Buy now pay later and loyalty points are not part of this release either. Product search, product pages, reviews and the catalogue are not part of this document.

## 6. Glossary

| Term | Meaning |
|---|---|
| Line item | One product, identified by its SKU, together with its quantity in the cart. |
| Subtotal | The sum of the line item totals, before any coupon, shipping or tax. |
| Item subtotal | The same as subtotal. The API uses this name. |
| Order total | Subtotal minus coupon discount, plus shipping, plus tax. |
| Hold | The period during which the stock of the cart items is kept for one customer. |
| Reservation | The record created by the system when checkout starts, which holds the stock. |
| Business day | Monday to Friday, except United States federal holidays. |
| SKU | The unique code of one product variant. |

## 7. Cart

The cart is where the customer collects items before checkout. It is available to guests and customers.

A cart can hold at most 20 different line items. A customer who tries to add a 21st different item is refused and is told that the cart is full. The same product in the same variant is one line item, however large its quantity.

The quantity of one line item cannot be more than 10. A customer who tries to set a quantity of 11 or more is refused and is told the limit. This limit applies even when the stock is larger, because the business wants to limit resellers.

When the customer changes a quantity or removes an item, the item total, the order subtotal and the order total are recalculated immediately without reloading the page. A quantity of 0 removes the line item.

A guest cart is kept for 7 days in the browser and on the server. A signed-in customer's cart is kept for 30 days. After that the cart is emptied without a message.

When a guest signs in, the guest cart and the customer's saved cart are merged. If the same SKU is in both carts, the quantities are added and the result is limited to 10. If the merged cart would have more than 20 different line items, the items that were added first are kept, the others are dropped, and the customer is told how many items were dropped.

The cart shows a message "Only N left" on a line item when the available stock of that SKU is 5 or fewer. The message is not shown for a stock of 6 or more.

If the price of an item changes while it is in the cart, the cart shows the new price and a notice that the price changed. The customer must see the notice before paying. ShopLane never charges a price that the customer has not seen.

A cart contains prices in United States dollars only. All amounts are rounded to the cent.

## 8. Stock hold

When the customer starts checkout, ShopLane holds the stock of every item in the cart for 30 minutes. The hold is created as one reservation for the whole cart. If one of the items has no stock left, no hold is created for any item, and the customer is told which items are out of stock.

When the hold expires, the customer is returned to the cart page and told that the items are no longer reserved. The items stay in the cart. The customer can start checkout again, and a new hold is created if the stock is still there.

A hold is released immediately when the order is paid, when the customer empties the cart, or when the customer cancels checkout.

A customer can have only one active hold. Starting checkout again while a hold is active replaces the old reservation with a new one and restarts the clock.

## 9. Coupons

Marketing issues coupon codes. A coupon is either a percentage coupon or a fixed-amount coupon.

A customer can apply one coupon code per order. Applying a second code while one is already applied is refused. The customer must remove the first code to use another one.

Coupon codes are not case-sensitive. The codes SAVE10 and save10 are the same code. Spaces before and after the code are ignored.

A coupon can only be applied when the order subtotal, before shipping and tax, is at least $25.00. If the customer removes items so that the subtotal falls below $25.00, the coupon is removed from the order and the customer is told.

A percentage coupon can never reduce the order subtotal by more than 50%. A fixed-amount coupon can never reduce the subtotal below $0.00.

A coupon applies to the item subtotal only. It never reduces the shipping cost or the tax. The tax is calculated on the subtotal after the coupon discount.

An expired or unknown coupon code is refused and the order total does not change. The customer sees the same message for an expired and for an unknown code, so that nobody can find valid codes by guessing.

Items marked Clearance are excluded from the discount of a coupon, but they count towards the $25.00 minimum.

A coupon marked as single-use by the customer can be used one time by each signed-in customer. A second try with the same single-use code on another order is refused with the message for an invalid code. A guest cannot use a single-use coupon.

## 10. Shipping

The customer chooses a shipping method at checkout after entering the address. Two methods are offered.

Standard shipping takes 5 to 7 business days and costs $5.99. Standard shipping is free when the order subtotal after any coupon discount is $75.00 or more.

Express shipping takes 2 business days and costs $14.99 whatever the order subtotal is.

An order paid before 2 p.m. Eastern time on a business day is handed to the carrier the same day. An order paid after 2 p.m. Eastern time, or on a weekend or a holiday, is counted from the next business day. The business days of a method are counted from the day the order is handed to the carrier.

ShopLane ships to the 50 United States only. An address with a PO box cannot be used with Express shipping. It can be used with Standard shipping.

The checkout shows the estimated delivery date range of each method, based on the rules above, before the customer chooses.

## 11. Address check

Every shipping address is checked before the customer can continue.

- The address needs a name, a first line, a city, a state, and a ZIP code. A second line and a phone number are optional.
- A line of the address can have at most 60 characters.
- The ZIP code is 5 digits, or 5 digits, a hyphen and 4 digits.
- The state must match the ZIP code.

When the address check finds a close match with a different spelling, the customer is shown up to 3 suggested addresses and can choose one or keep what was typed. A customer who keeps the typed address takes the risk of a delayed delivery, and the checkout does not block them.

A signed-in customer can save up to 10 addresses. One of them is the default.

## 12. Sales tax

Sales tax is calculated from the shipping address and shown as its own line before the customer pays. The tax is calculated after the coupon discount and is applied to the item subtotal and, in states where shipping is taxable, to the shipping cost.

No sales tax is charged on orders shipped to Delaware, Montana, New Hampshire or Oregon. The tax line still appears and shows $0.00.

The tax is rounded to the cent for the whole order, with halves rounded up. It is not rounded line by line.

If the customer changes the shipping address, the tax and the order total are recalculated before the customer can pay.

## 13. Payment

A customer can pay by credit card or debit card, or with a digital wallet. A guest can check out without creating an account.

The customer sees the order total, with every line, on the same screen as the Place order button.

If the card is declined, the customer is told "Your card was declined" and the order stays in the status Payment pending. The customer can try again with the same card or another one.

After 3 failed payment attempts on the same order, checkout is locked for that customer for 15 minutes. The lock counts guests by their session and customers by their account. A lock does not release the stock hold.

When the payment provider asks for a 3-D Secure check, the customer is taken to the provider's page. A check that is abandoned or failed counts as one failed payment attempt.

When payment succeeds, the order gets the status Paid, the stock of the items is reduced, and the order number is shown. An order number is "SL-" followed by 8 digits.

Pressing Place order twice, or sending the same request twice, must create only one order and charge the customer only once.

If the price of an item or the shipping cost changed between the moment the customer saw the total and the moment of payment, the payment is not taken. The customer is shown the new total and must confirm it.

### 13.1 Saved cards

A signed-in customer can save up to 5 cards. The card number is never stored by ShopLane. ShopLane stores only a token from the payment provider, the brand, the last 4 digits and the expiry date. A customer can remove a saved card at any time. A card that has expired cannot be chosen at checkout and is shown as expired.

### 13.2 Guest order lookup

A guest who has paid receives an email with a link to follow the order. The link is valid for 24 hours. After that the link no longer shows the order and the guest is asked to create an account or contact support.

### 13.3 Fraud review

The first order of an account, or of a guest session, whose total is above $1,500.00 is paid normally but is marked for review. A marked order is not packed until a support agent has released it. The review takes at most 2 business days. The customer sees the order as Paid and is not told about the review.

## 14. Order lifecycle

An order has one status at any time.

| Status | Meaning |
|---|---|
| Payment pending | The order exists, and payment has not succeeded. |
| Paid | Payment succeeded. |
| Packed | The warehouse has packed the order. |
| Shipped | The carrier has the order. |
| Delivered | The carrier has delivered the order. |
| Cancelled | The order was cancelled before shipping. |
| Refunded | The whole order was refunded. |

The normal path is Payment pending, Paid, Packed, Shipped, Delivered. An order can be cancelled while it is Payment pending, Paid or Packed. An order that is Shipped or Delivered cannot be cancelled. A Delivered order can only be returned, as described in the returns policy.

A Payment pending order that has not been paid after 24 hours is cancelled by the system, and the stock hold, if any, is already released.

A support agent can cancel an order that is Paid or Packed on behalf of the customer, and must give a reason. The reason is written to the audit log.

## 15. Notifications

The customer receives an email in these cases.

- When the payment succeeds: the order confirmation. An order confirmation email is sent within 2 minutes of a successful payment. It contains the order number, the items and the order total.
- When the order is shipped: an email with the carrier name and the tracking number, sent within 15 minutes of the change to Shipped.
- When the order is cancelled: an email that says the order is cancelled and when the refund will arrive.
- When a refund is issued: an email with the amount and the payment method.

No email is sent when the order is Packed. No marketing text is added to these emails.

## 16. Tracking

When the order is Shipped, the customer sees the carrier and the tracking number on the order page. Before the order is shipped there is no tracking number, and the order page says that the tracking number will be shown after shipping.

## 17. Non-functional requirements

### 17.1 Security and privacy

Card numbers are entered in the payment provider's hosted fields. ShopLane never stores or logs a full card number or a card security code.

Personal data of a guest is deleted 24 months after the order was delivered. A customer can ask for the deletion of the account. The request is carried out within 30 days. Orders needed for tax records are kept without the personal data of the customer.

All traffic is encrypted. Passwords are not part of this document.

### 17.2 Audit

Every change of order status is written to the audit log with the time and the actor. The actor is the customer, the system, a support agent or a warehouse operator.

### 17.3 Performance

The cart page loads in under 2 seconds at the 95th percentile on a regular mobile connection. Recalculating the totals after a quantity change takes under 500 milliseconds at the 95th percentile.

### 17.4 Accessibility and browsers

The checkout meets the WCAG 2.2 level AA rules. It works on the last two major versions of Chrome, Safari, Firefox and Edge, and on the mobile browsers of iOS and Android released in the last two years.

### 17.5 Availability

The checkout is available 99.9% of each month. A maintenance window is announced 48 hours before it starts.

## 18. Analytics

The following events are sent to the analytics service, with the cart value in cents and without any personal data: checkout started, shipping method chosen, coupon applied, coupon refused, payment failed, payment succeeded, hold expired. Events are not part of the customer interface and are checked by the analytics team.

## 19. Dependencies and rollout

The payment provider's hosted fields and 3-D Secure pages are a dependency. The release is rolled out to 10% of the customers for one week, then to all customers. The old checkout stays available for one release as a fallback.

## 20. Risks

| Risk | Mitigation |
|---|---|
| The payment provider is slow or down | The checkout shows a clear error and keeps the cart. |
| The hold keeps popular items from other customers | The hold length is reviewed after the first month. |
| Customers do not understand the tax line | The line is shown before the Place order button with a short explanation. |

## 21. Open questions

- Should Apple Pay be shown as its own button? Product has not decided.
- Should guests be able to save a card for their next visit? Not decided, and not part of this release.

## Appendix A. User journeys

The journeys describe what the customer does and what the system does at each step. They are examples and do not add rules.

### A.1 A guest buys one item

1. Tom opens a product page and adds a phone to the cart. The system creates a guest session token and a guest cart.
2. Tom opens the cart. The cart shows one line item, the item subtotal and no shipping yet.
3. Tom starts checkout. The system creates a reservation for the phone and holds the stock.
4. Tom types a shipping address. The system checks the address. The ZIP code is valid and the state matches.
5. The checkout shows Standard and Express with their prices and delivery estimates. Tom chooses Standard.
6. The checkout shows the tax as its own line and the order total.
7. Tom enters the card in the hosted fields and presses Place order.
8. The payment succeeds. The order gets the status Paid, the stock is reduced, and the confirmation page shows the order number.
9. Tom receives the confirmation email within 2 minutes, with a link to follow the order.

### A.2 A customer comes back to a saved cart

1. Maria signs in. Her saved cart from last week is merged with the empty guest cart of this visit.
2. One of the items is now sold out. The cart shows the item with the message that it is out of stock, and the Checkout button stays disabled until she removes it.
3. Maria removes the item and starts checkout. Her default address and her saved card are selected.
4. She applies the coupon SAVE10 and places the order.

### A.3 A payment fails

1. A customer presses Place order with a card that is declined.
2. The customer sees "Your card was declined", the order is Payment pending, and the stock hold continues.
3. The customer tries a second card, and it is declined as well. This is the second failed attempt.
4. The customer tries a third card, and it is declined. This is the third failed attempt. Checkout is locked for 15 minutes for this customer.
5. After 15 minutes the customer returns. If the hold has expired in the meantime, the customer is sent back to the cart and must start checkout again.

### A.4 A customer cancels

1. A customer sees that an order has the status Paid and asks to cancel it.
2. The system checks the status. The status is Paid, so the cancel is allowed.
3. The order becomes Cancelled, the stock is put back, a refund is started and the customer receives the cancel email.

## Appendix B. Data model

This appendix names the data that the checkout keeps. It is for the engineers and the testers. It is not a database design.

### B.1 Cart

| Field | Type | Rule |
|---|---|---|
| cart_id | text | Created when the first item is added |
| owner | text | The guest session or the customer |
| items | list | At most 20 line items |
| coupon | text or empty | At most one |
| updated_at | time | Used to delete old carts after 7 days for a guest and 30 days for a customer |

### B.2 Line item

| Field | Type | Rule |
|---|---|---|
| sku | text | Must exist in the catalogue |
| quantity | integer | 1 to 10 |
| unit_price_cents | integer | The price at the moment of the last cart change |

### B.3 Reservation

| Field | Type | Rule |
|---|---|---|
| reservation_id | text | One active reservation per owner |
| items | list | Copy of the cart items |
| expires_at | time | Created time plus the hold length |

### B.4 Order

| Field | Type | Rule |
|---|---|---|
| order_id | text | Never shown to the customer |
| order_number | text | "SL-" and 8 digits, unique |
| status | text | One of the statuses in section 14 |
| review_flag | yes or no | Yes for a marked order, as in section 13.3 |
| total_cents | integer | Subtotal minus discount plus shipping plus tax |
| delivered_at | time | Set when the order becomes Delivered, used for the return period |

### B.5 Payment attempt

| Field | Type | Rule |
|---|---|---|
| attempt_id | text | One per press of Place order with a different Idempotency-Key |
| result | text | succeeded, declined or authentication_failed |
| order_id | text | The order the attempt belongs to |

A failed attempt counts towards the lock of 3 attempts. A request that repeats an earlier Idempotency-Key does not create a new attempt.

## Appendix C. Worked calculations

The calculations are examples for the engineers and the testers. They use the rules in the sections above. In the examples, a state with a tax of 8% where shipping is taxable is called state T, and Delaware is a state with no sales tax.

### C.1 A coupon and free shipping

A cart has an item subtotal of $100.00. The coupon SAVE10 takes 10%, which is $10.00. The subtotal after the discount is $90.00. This is at least $75.00, so Standard shipping is free. In state T the tax is 8% of $90.00, which is $7.20. The order total is $90.00 plus $0.00 plus $7.20, which is $97.20.

### C.2 Express shipping in a state where shipping is taxable

The same cart with Express shipping. The tax is calculated on $90.00 plus $14.99, which is $104.99. 8% of $104.99 is $8.3992, which is rounded to $8.40. The order total is $90.00 plus $14.99 plus $8.40, which is $113.39.

### C.3 A coupon that makes shipping not free

A cart has an item subtotal of $80.00. Without a coupon, Standard shipping is free. With SAVE10 the discount is $8.00 and the subtotal after the discount is $72.00. This is below $75.00, so Standard shipping costs $5.99.

### C.4 The limit of 50%

The coupon SPRING60 takes 60%. On a cart of $80.00 the coupon would take $48.00, but a percentage coupon can never reduce the order subtotal by more than 50%. The discount is $40.00, and the subtotal after the discount is $40.00.

### C.5 A state with no sales tax

A cart in Delaware has an item subtotal of $50.00 and no coupon. Standard shipping costs $5.99. The tax is $0.00. The order total is $55.99.

### C.6 Rounding of the tax

A cart has an item subtotal of $33.33 and the tax rate is 7.5% with shipping not taxable. The tax is $2.49975, which is rounded to $2.50 for the whole order. With Standard shipping of $5.99 the order total is $41.82.

### C.7 Clearance items and the minimum

A cart has a lamp of $40.00 and a clearance item of $20.00. The subtotal is $60.00, and it is at least $25.00, so the coupon SAVE10 can be applied. The coupon takes 10% of the lamp only, which is $4.00. The subtotal after the discount is $56.00.

### C.8 A fixed-amount coupon

The coupon WELCOME5 takes $5.00. On a cart of $25.00 it takes $5.00 and the subtotal after the discount is $20.00. On a cart of $24.99 the coupon is refused because the subtotal is below $25.00.

## Appendix D. Edge cases and decisions

| Situation | What the system does |
|---|---|
| The customer adds a 21st different item | The add is refused and the cart is full message is shown. |
| The customer adds the same SKU again and the quantity would be 11 | The add is refused and the quantity limit message is shown. The cart is not changed. |
| The customer changes the quantity to 0 | The line item is removed. |
| The coupon minimum is no longer met after a removal | The coupon is removed and the customer is told. |
| The customer has a coupon and changes the shipping method | The coupon stays. Only the shipping and the tax are recalculated. |
| A price changes during payment | The payment is not taken. The customer must confirm the new total. |
| The hold expires while the customer types the card | The Place order request is refused with the hold expired message. The cart is kept. |
| The customer presses Place order twice | One order is created and one charge is made. |
| The payment provider does not answer | The order stays Payment pending and the customer is told that the payment could not be confirmed. The customer must not be charged twice if they try again. |
| A guest opens the order link after the link expired | The guest is told that the link has expired. |
| The customer changes the shipping address after choosing Express to an address with a PO box | The method is changed back to Standard and the customer is told. |
| The order is placed with a total of $1,500.01 on a new account | The order is Paid and marked for review. |
| The order total is exactly $1,500.00 | The order is not marked for review. |
| A customer cancels a Packed order | The order becomes Cancelled. The warehouse is told to stop and to put the items back. |

## Appendix E. Support and back office

A support agent can open any order by its order number. The agent sees the status, the items, the totals, the payment result, the audit log and the notes of earlier contacts. The agent can cancel a Paid or Packed order, release a marked order, and start a return on behalf of the customer. The agent cannot change the amount of an order, cannot see a card number, and cannot send an email with a freely written text from this screen.

A warehouse operator sees the orders that are Paid and not marked for review. The operator changes the status to Packed and then to Shipped and enters the carrier and the tracking number. A marked order does not appear in this list until a support agent has released it.

Every action of an agent or an operator is written to the audit log with the name of the person.

## Appendix F. Test strategy and release criteria

QA tests the checkout at three levels. Each rule in this document has at least one test case. The API is tested without the screens. The screens are tested with the payment provider's test cards. The whole path from the cart to the delivered order is tested on a small and a large screen.

The release is allowed when the following are true.

- Every rule in sections 7 to 16 has a passing test.
- The checkout passes an automated check of the WCAG 2.2 level AA rules and a manual check with a screen reader.
- No defect of the highest or second highest severity is open.
- The performance goals in section 17.3 are met on the test environment.
- The rollout plan in section 19 is approved by the product owner.

## Appendix G. Frequently asked questions

**Can a guest use a coupon?** Yes, except for a coupon that is marked as single-use by the customer.

**Why can a customer buy at most 10 of one item?** To limit resellers. The limit is the same for every product.

**What happens to the stock hold when a payment fails?** The hold stays until it expires or the order is paid.

**Does the tax change when a coupon is used?** Yes. The tax is calculated after the coupon discount.

**Is the full card number stored?** No. ShopLane never stores or logs a full card number or a card security code.
