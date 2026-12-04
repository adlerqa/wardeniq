# Checkout: UX acceptance criteria, QA notes and meeting notes

| Field | Value |
|---|---|
| Document | UX-CHK-011 |
| Owner | Design, QA and Product |
| Release | 4.2 |
| Status | Living document, updated after every checkout meeting |

## 1. How to read this document

This document has four parts. Part A lists the exact texts the customer sees. Part B lists behaviour rules for each screen. Part C lists the emails. Part D holds the notes of the checkout meetings, with the decisions that were taken. The meeting notes are the latest information. When a decision in Part D changes a rule in another document, the decision wins, and the owner of the other document updates it when time allows.

## Part A. Screen messages

These are the exact texts the customer sees. A message is shown next to the field or the item it belongs to, unless it says otherwise.

### A.1 Cart

- Cart is full: "Your cart can hold up to 20 different items."
- Quantity too high: "You can buy up to 10 of each item."
- Low stock: "Only N left" where N is the available stock, shown when the stock is 5 or fewer.
- Price changed: "The price of this item changed. Please check your cart."
- Out of stock at checkout start: "These items are out of stock: <names>. Remove them to continue."
- Empty cart: "Your cart is empty."
- Items dropped when carts are merged: "N items could not be added because your cart is full."
- Quantity changed: the totals change without a page reload and without a message.

### A.2 Coupons

- Second coupon: "Only one code can be used per order."
- Unknown or expired coupon: "This code is not valid."
- Coupon below the minimum: "Add $X.XX more to use this code." where X.XX is the amount still missing to reach $25.00.
- Coupon removed because the subtotal fell below the minimum: "The code was removed because your order is below $25.00."
- A coupon that was applied shows the code, the amount of the discount and a Remove link.

### A.3 Address and shipping

- Missing required field: "Enter your <field name>."
- Line too long: "This line can have up to 60 characters."
- ZIP code format: "Enter a ZIP code with 5 digits or 5 digits, a hyphen and 4 digits."
- State and ZIP code do not match: "The state does not match the ZIP code."
- Suggested addresses: "Did you mean one of these?" with up to 3 suggestions and a button "Use what I typed".
- Express with a PO box: "Express shipping is not available for PO boxes."
- Delivery estimates: "Standard: 5 to 7 business days" and "Express: 2 business days".
- Free shipping: the Standard method shows "Free" when the subtotal after the discount is $75.00 or more.

### A.4 Payment and order

- Hold expired: "Your items are no longer reserved. Please check your cart."
- Card declined: "Your card was declined."
- Checkout locked after 3 failed payments: "Too many attempts. Try again in 15 minutes."
- Total changed: "The total changed to $X.XX. Please confirm to continue."
- 3-D Secure abandoned: "We could not confirm your card. Try again or use another card."
- Slow network: the Place order button shows a spinner and is disabled until the answer comes back.
- Confirmation page: "Thank you. Your order number is SL-XXXXXXXX."

### A.5 Orders and accounts

- Guest link expired: "This link has expired. Create an account or contact support."
- Order not found: "We could not find this order."
- Tracking before shipping: "Your tracking number will be shown after your order ships."
- Cancel not possible: "This order can no longer be cancelled."
- Return window closed: "The 30 days to return this order have passed."
- Saved card expired: "This card has expired."
- Saved card limit: "You have reached the limit of saved cards. Remove one to add another."

## Part B. Behaviour rules

### B.1 Cart and checkout

- Every change in the cart updates the totals within half a second.
- The Checkout button is disabled while the cart is empty.
- Starting checkout creates the stock hold. A timer is not shown to the customer, but the hold expiry message in A.4 is shown when the customer returns to a checkout page after the hold ended.
- The order total shown at the last step is the amount charged to the card, to the cent.
- The coupon field is on the cart page and again on the payment step.

### B.2 Payment

- After a successful payment, the confirmation page shows the order number, and the browser Back button must not send the order again.
- If the network is slow and the customer presses Place order again, the second press is ignored while the first request is running, and a customer is never charged twice.
- A declined card keeps the customer on the payment step with the entered address and the shipping method kept.
- The card fields are the payment provider's hosted fields. The page never shows a full card number after entry. Saved cards are shown as the brand and the last 4 digits.

### B.3 Accessibility

- Every form error is shown next to the field and is also read out by a screen reader. Focus moves to the first field with an error.
- The whole checkout can be completed with the keyboard only.
- The colour contrast of text is at least 4.5 to 1. Errors are not shown by colour alone.
- Every button and link has a visible focus outline.
- Images that carry information have a text alternative.

### B.4 Responsive layout and browsers

- The checkout works from a screen width of 320 pixels up.
- On a screen narrower than 768 pixels the order summary is a collapsed panel above the payment fields. On a wider screen it is a column on the right.
- Supported browsers are the last two versions of Chrome, Safari, Firefox and Edge.

### B.5 Accounts and guests

- A guest who creates an account after the order sees that order in the order history.
- A guest who does not create an account follows the order with the link in the confirmation email.
- A signed-in customer sees saved addresses and saved cards. The default address is selected at the start of checkout.

## Part C. Emails

### C.1 Order confirmation

Subject: "Your ShopLane order SL-XXXXXXXX". Sent within 2 minutes of the payment. The body has the order number, the list of items with quantities and prices, the discount, the shipping, the tax, the total, the shipping address and the method with its estimated delivery range. For a guest the body also has the order link.

### C.2 Shipped

Subject: "Your order is on its way". Sent within 15 minutes of the change to Shipped. The body has the carrier, the tracking number and the link of the carrier.

### C.3 Cancelled

Subject: "Your order was cancelled". The body says that the refund will arrive in 3 business days.

### C.4 Refund issued

Subject: "Your refund". The body has the amount, the payment method and the sentence that the money arrives within 5 to 7 business days.

### C.5 Rules for all emails

- No marketing text and no coupon codes.
- The sender name is "ShopLane".
- The email is in plain language at a reading level of about 8th grade.

## Part D. Meeting notes

### Meeting of 13 October

Attendees: product, checkout engineers, QA, support.

Decision: the error texts in Part A are final for the first release. Changes need design approval.

Decision: the order summary stays collapsed on small screens.

Action for QA: prepare the test data in section E.

### Meeting of 27 October

Attendees: product, checkout engineers, QA, support, legal.

Decision: the link in the guest order email is valid for 72 hours instead of 24 hours, because guests with an order that ships in two days could not follow it. This replaces the 24 hours written in the PRD.

Open question: should the return period be longer during the holidays? Legal prefers to wait. Nobody decided. Until product answers, the policy stays at 30 days.

Action for support: collect the number of calls about guest links.

### Meeting of 10 November

Attendees: product, checkout engineers, QA, support.

Decision 1: the stock hold during checkout is cut from 30 minutes to 15 minutes, because the hold kept popular items out of stock for other customers. This replaces the 30 minutes written in the PRD. The message "Your items are no longer reserved. Please check your cart." stays the same.

Decision 2: the wishlist is moved to the next quarter. It is not part of this release and needs no tests now.

Decision 3: gift cards, subscriptions and international shipping stay out of this release, as written in the PRD.

Open question: should Apple Pay be offered? Nobody decided. Until product answers, the digital wallet option is whatever the payment provider shows by default.

Action for QA: the support team wants to be sure a customer is never charged twice when the network is slow and the customer presses Place order again.

### Meeting of 17 November

Attendees: product, checkout engineers, QA, payments.

Decision: a signed-in customer can save up to 3 cards instead of 5, because the payment provider charges for every stored token. This replaces the 5 cards written in the PRD. A customer who already has more than 3 saved cards keeps them and cannot add another.

Decision: the fraud review threshold of $1,500.00 stays as it is.

Open question: should buy now pay later be offered at launch? Payments will talk to two providers. Nobody decided, and it is not part of this release.

Note: the loyalty program is not launched. Nothing about points is built.

Action for engineering: update the PRD with the decisions of 27 October and 17 November when time allows.

## Part E. Test data

These values exist in the test environment only.

| Item | Value |
|---|---|
| Coupon SAVE10 | 10% off the item subtotal, no expiry |
| Coupon WELCOME5 | $5.00 off, single-use per signed-in customer |
| Coupon SPRING60 | 60% off, limited by the 50% rule |
| Coupon OLD2025 | Expired |
| Payment token tok_visa_ok | A card that is accepted |
| Payment token tok_declined | A card that is always declined |
| Payment token tok_3ds_required | A card that asks for a 3-D Secure check |
| SKU LAMP-01 | A lamp, $40.00, stock 50 |
| SKU RUG-02 | A rug, $60.00, stock 50 |
| SKU PHONE-03 | An electronic item, $300.00, stock 3 |
| SKU SALE-04 | A final sale item, $15.00, stock 20 |
| SKU CLR-05 | A clearance item, $20.00, stock 20 |

## Part F. Known issues from the last release

- The cart total sometimes showed the old value for a moment after a quantity change on slow phones.
- A customer who pressed the Back button after paying could see the payment page with an empty card field.
- The tax line showed $0.00 for a short time before the tax was calculated. It must show a placeholder until the value is known.
- The hold expiry message was shown in a language mix for a few customers who changed the browser language.

## Part G. Screen by screen

### G.1 Cart screen

The cart screen shows a list of line items, the coupon field and the totals.

- Each line item shows the image, the name, the unit price, a quantity stepper and a Remove link.
- The quantity stepper goes from 1 to 10. A customer can type a value. A value above 10 shows the message "You can buy up to 10 of each item." and the quantity does not change.
- The Remove link removes the line item without asking. A message "Item removed" with an Undo link is shown for 5 seconds.
- The totals show the item subtotal, the discount, an estimate of the shipping and the order total. The tax is not shown on this screen, because the address is not known yet.
- The Checkout button is at the bottom on small screens and in the summary column on large screens.

### G.2 Address screen

- The fields are in this order: name, first line, second line, city, state, ZIP code, phone.
- A signed-in customer sees the saved addresses as cards. The default address has the label "Default". A customer can add a new address or choose another one.
- The address check runs when the customer leaves the ZIP code field and again when the customer presses Continue.
- If the check gives suggestions, they are shown under the form with the question "Did you mean one of these?" The customer can choose one, or press "Use what I typed".
- The Continue button is disabled while a required field is empty.

### G.3 Shipping screen

- The two methods are radio buttons. Standard is selected at the start.
- Each method shows the name, the price, the delivery estimate and, for Standard, the word "Free" when the subtotal after the discount is $75.00 or more.
- For an address with a PO box, the Express method is shown as disabled with the message "Express shipping is not available for PO boxes."
- A change of the method updates the shipping, the tax and the total at once.

### G.4 Payment screen

- The order summary shows every line: item subtotal, discount, shipping, tax and order total.
- A signed-in customer with saved cards sees them first. A customer can choose a saved card or enter a new one.
- A new card is entered in the provider's hosted fields. A signed-in customer sees a box "Save this card" that is checked at the start. The box is not shown when the customer already has the maximum number of saved cards.
- The Place order button shows the total, for example "Place order $97.20".
- A guest sees the box "Create an account after the order" with no fields. The account is created on the confirmation page.

### G.5 Confirmation screen

- It shows "Thank you. Your order number is SL-XXXXXXXX." and the summary of the order.
- It shows the estimated delivery range of the chosen method.
- A guest sees a button to create an account and the note that the order link was sent by email.
- The page cannot be used to send the order again. The Back button does not resend the order.

### G.6 Order history and order detail

- The order history lists the orders, newest first, 20 per page with a Load more button.
- The order detail shows the status, the items, the totals, the address and the tracking when the order is shipped.
- The order detail has a Cancel button when the status is Payment pending, Paid or Packed, and a Return button when the status is Delivered and the return period has not ended.
- A Return button for an order that was delivered more than 30 days ago is not shown. If the customer opens the return link by hand, the message "The 30 days to return this order have passed." is shown.

## Part H. Field rules

| Field | Rule | Message |
|---|---|---|
| Name | Required, up to 60 characters | "Enter your name." |
| First line | Required, up to 60 characters | "Enter your address." |
| Second line | Optional, up to 60 characters | "This line can have up to 60 characters." |
| City | Required, up to 60 characters | "Enter your city." |
| State | Required, two letters, must match the ZIP code | "The state does not match the ZIP code." |
| ZIP code | Required, 5 digits or 5 digits, a hyphen and 4 digits | "Enter a ZIP code with 5 digits or 5 digits, a hyphen and 4 digits." |
| Phone | Optional, 10 digits | "Enter a phone number with 10 digits." |
| Coupon code | Optional, up to 32 characters | "This code is not valid." |
| Quantity | Whole number from 1 to 10 | "You can buy up to 10 of each item." |

The error of a field is shown when the customer leaves the field and again when the customer presses Continue. When more than one field has an error, the focus moves to the first one.

## Part I. Writing rules for the interface texts

- Short sentences. No jargon. No exclamation marks.
- A message says what happened and what to do next.
- Amounts are shown with a dollar sign and two decimals, for example $5.99. Thousands are separated with a comma, for example $1,500.00.
- Dates in the interface are written like "Nov 10". Dates in emails are written like "November 10, 2026".
- The same word is used for the same thing: "order", "item", "code" and "refund".

## Part J. Design review of 3 November

Attendees: design, product, checkout engineers.

Decision: the Place order button is the strongest colour on the payment screen and no other button uses it.

Decision: the Express method is written as "Express" and not as "Fast". Nobody wants a name that suggests a delivery in less than 2 business days.

Decision: the order summary on small screens shows the total in the collapsed header, so the customer sees the amount before opening it.

Open question: should the confirmation page show product recommendations? Product said no for this release.

Rejected: a progress bar with percentages. The checkout has four steps and a step counter is enough.

## Part K. Quality checklist for testers

Before a build is accepted, a tester walks through these checks.

1. Add 20 different items. Add a 21st. The cart is full message appears.
2. Set one quantity to 10. Set it to 11. The quantity message appears.
3. Apply SAVE10 on a cart of $20.00 and see "Add $5.00 more to use this code."
4. Apply SAVE10 and then WELCOME5. The second code is refused with "Only one code can be used per order."
5. Apply SPRING60 to a cart of $80.00 and check that the discount is $40.00.
6. Start checkout and wait until the hold has expired. Press Place order and see the hold expired message.
7. Pay with tok_declined three times and see the lock message.
8. Pay with tok_visa_ok and press the Back button on the confirmation page. No second order is sent.
9. Pay with tok_3ds_required and abandon the check. The message about the card check appears and the attempt counts as failed.
10. Open the order link of a guest order after 72 hours. The expired link message appears.
