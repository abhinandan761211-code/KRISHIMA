# Retailer Workspace — decisions needed before the next phases

These are questions that must be **answered by the product owner**, not by code. Each one changes
the schema and the API, so building it without a decision would mean rewriting it later. Nothing
below is partially built: the columns and endpoints added in this sprint (Phase 1 + 2) do not
presuppose any of these answers, and no code path reads them.

---

## 1. Billing and tax

What exists now: an order carries `quantity_units × price_per_unit = total_amount`, a single
inclusive figure. There is no invoice, no tax line and no billed-to identity beyond the farmer's
account. Farm-supply rates differ from produce: seeds and fertilizer attract **GST 5%** in most
cases, crop-protection chemicals **18%**, hand tools **12%/18%** by HSN, and many fertilizers are
**price-controlled**; an unregistered shop often cannot charge GST at all.

Decisions needed:

- Is a price **tax-inclusive**, or shown ex-tax with tax added at checkout?
- Does the platform issue an **invoice** (a numbered, immutable document), or does the shop keep
  its own billing and KRISHIMA only records value? If KRISHIMA issues invoices: numbering scheme
  (per shop, per financial year) and the legal entity on the invoice.
- Is the shop's **GSTIN** captured and verified, and do B2C orders show a simplified bill only?
- Should HSN/SAC and per-category tax slabs be a catalogue attribute or a per-product field?
- When a price is corrected (`POST /shop-orders/{id}/price`), what happens to an already-issued
  invoice?
- Is negative/credit-note handling in scope for cancellations? *(Today cancellation reverses the
  agreed value out of reported `order_value`; it does not emit a credit note.)*

## 2. Payment settlements / payouts

What exists now: `shop_order_payments` lets the shop **record** money it received (cash, UPI,
bank transfer). There is no gateway, no escrow, no payout, no reconciliation. Reports show
`order_value` and `payments_received` as two separate numbers, and never add them.

Decisions needed:

- Does KRISHIMA **hold** money (collection account + payout to the shop), or does the farmer pay
  the shop directly and KRISHIMA only records it (today's model)?
- If payouts: provider (Razorpay Route / Cashfree / PayU), KYC of the shop, settlement cadence
  (T+1/T+3), payout fees, and who carries chargebacks.
- Is a platform commission charged per order — on order value or on collected payments, deducted
  at settlement or invoiced monthly?
- How are **partial payments** and credit ("pay later") treated — may a confirmed-but-unpaid order
  be collected/delivered, and is outstanding balance a shop-facing field? *(Today an order of any
  payment state can be collected; `outstanding` is reported per order and per customer.)*
- Who may record a payment (owner only, or staff with a permission), and can a recorded payment be
  **edited or voided**? Today it cannot — the table is append-only.

## 3. Returns and refunds

What exists now: an order can be **cancelled** before completion (`requested` or `confirmed`),
restoring the allocated stock to the batch or pool it came from. Nothing handles a return
*after* delivery, a partial return, or a refund of money.

Decisions needed:

- Return window (e.g. 3 days), who approves (shop, platform, or automatic), and for which
  categories (e.g. no returns on opened crop-protection chemicals)?
- Partial return: does the farmer return some units of an order, and does stock go back to the
  **original batch** (possibly already expired by then) or to a quarantine batch?
- Refund method: original payment method, wallet credit, or shop-issued credit note?
- With no payouts yet, a refund is bookkeeping. Once payouts exist: whose balance is debited, and
  what is the refund SLA?
- Does a return require photographic evidence; is there a return **shipment** (pickup from the
  farmer), and does the delivery/transport module carry it?

## 4. Coupons

Nothing exists. There is no discount field: the order's total is quantity × price, stored per
order and never taken from the client.

Decisions needed:

- Platform-wide coupons, shop-issued coupons, or both — and who funds the discount (platform or
  shop)?
- Scope: order-level or product-level; minimum order value; first-purchase only; per-customer use
  limit; combination rules.
- Does the discount reduce `total_amount` (and thus reported order value), or is it a separate
  line so gross and net differ?
- Are coupons applied at request time and **snapshotted** (like price), re-validated at
  confirmation, or re-checked at delivery?
- Concurrency: redemption limits must hold under simultaneous confirmations — a counter with a
  conditional update, the same pattern stock allocation already uses.

## 5. Product / shop reviews

Nothing exists. Reviews matter because trust is the whole point of a local supplies shop.

Decisions needed:

- Can only a **verified buyer** review (one review per order, or per product)? Is it moderated?
- Who moderates — the shop (replies only) or platform staff? Is there a public reply?
- Does a review affect ranking or badges, or is it display only?
- Star rating on the shop, on products, or both; are partially returned and cancelled orders
  excluded?
- Regional-language reviews, and whether they feed AI summaries (as posts do)?

## 6. Shop verification

`shops.verification_status` exists with the four states (`unverified`, `pending`, `verified`,
`rejected`) and a CHECK constraint, but **nothing transitions it** and nothing enforces a
downstream effect. Every shop is created `unverified`, and today verification only gates nothing.

Decisions needed:

- What documents prove a shop (GSTIN, shop licence, a photo of the premises)? Is self-declaration
  enough for a first launch?
- Who reviews — a staff role (e.g. `store_verifier`), or an external KYC vendor?
- What does verification **unlock**? Publish products, accept orders, receive payouts, show a
  badge in the catalogue, appear in search — or several of these?
- What happens to an **existing shop with live orders** when it is rejected or suspended? Are
  in-flight orders refunded, cancelled, or completed first?
- Is there an appeals flow and periodic re-verification? What is the expiry date of a
  verification?
- Also open: the **timezone** question. Batch expiry and "today" currently use India's date
  (`india_today`, the same helper as the Crop Calendar), so a shop in another timezone — or a
  future multi-state rollout — would need a per-shop timezone column and a rule for which date
  counts in which report.
