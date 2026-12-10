# Changelog

## Phase 1: one source of truth (2026-12-10)

Every number now traces to stored records. Pages share one metrics window, one replenishment engine, one fee model and one agent registry. See `docs/phase1-data-map.md` for the page-by-page map.

### Added
- **Metrics service.** All sales metrics cover the last N full days in India time (today is excluded until it ends). Overview, Sales Analytics, Business reports and Selling now show identical values.
- **Sales channels.** An optional `channel` column for `Sales_History` imports (Amazon, Flipkart, Meesho, Shopify, Instagram; aliases accepted). The demo seed is split across channels. Selling and Sales Analytics show revenue per channel, and sales without a channel appear as **Unassigned**.
- **Replenishment engine.**
  - Nets off inbound stock (undelivered escrow orders).
  - Reorder point = demand over lead time + safety stock, at a service level that defaults to 95%.
  - Chooses the supplier by landed cost + stockout cost.
  - Skips expired quotes, respects MOQ, and flags unverified suppliers, who always need approval.
  - Shows a "Why" panel on every recommendation.
  - Used by Overview, the reorder plan, the product drawer, the AI procurement selector, the scheduled agent and the Forecast agent.
- **Inventory-aware pricing.**
  - No price cuts while stock cover is below lead time + safety days.
  - Guardrails on net margin for the worst active channel, after GST, commission and fees, shipping, packaging and returns. This is the same model as the Profit Calculator.
  - Prices are whole rupees, with optional charm pricing (…9).
  - New mandate fields: `minNetMarginPct` (8%), `serviceLevelPct` (95%) and `charmPricing` (on).
- **Supplier history from the ledger.** Purchase orders, supplier scores (delivery, fulfilment, price, negotiation) and PO alerts all come from escrows and negotiations: `GET /api/suppliers/performance`.
- **Festival events table.**
  - Stored per seller, with corrected 2027 dates: Holi 22 Mar, Navratri 30 Sep, Dussehra 9 Oct, Diwali 29 Oct.
  - Added events: Sankranti/Pongal, Republic Day, Valentine's Day, Eid, Raksha Bandhan, Independence Day, Prime Day, wedding seasons and Christmas.
  - Marketplace sale windows are marked **Estimated**, and sellers can edit and confirm them: `PATCH /api/festivals/{key}`.
- **Negotiation strategy.**
  - EcomMind opens below target, concedes in planned steps, cites competing valid quotes and stops at a walk-away price.
  - At autonomy level 2 the strategy goes to the approval queue (and "Start strategy" on the negotiation approves it). Level 3 runs it; level 1 only proposes it.
- **Business reports API.** `/api/reports/sales`, `/financial`, `/inventory` and `/supplier`.
- **Notifications API.** `/api/analytics/notifications` builds alerts from purchase orders, reorder points, approvals and return risk.
- **One agent registry.** `backend/app/data/agents.json` feeds the seed, agent prices, the landing page, Overview and the header.
- **Limits component.** The daily mandate budget and the wallet micro-payment limit are shown side by side.
- **Tests.** Unit tests for metrics, the replenishment engine, pricing guardrails, festival dates, channel import, the supplier ledger and negotiation strategy (`backend/tests/test_phase1.py`).

### Changed
- Expired supplier quotes show **Expired** and are never marked "best".
- The wallet ledger groups repeated agent calls, e.g. "40 × Return Risk Agent call", and each group expands.
- Demo stock movements are in chronological order: opening stock comes first.
- The Overview marketplace card names all 5 channels.
- Agent Marketplace no longer shows invented ratings, and call counts are real.
- Settings and Selling use the net-margin floor. The old gross-margin floor no longer drives any decision and is hidden.

### Removed
Browser-side seeded festivals, supplier history and scores, the hard-coded AI supplier pick, seeded report history, seeded notifications, and the duplicate agent list.

### Still simulated
- All money: the wallet, top-ups, escrow and supplier payments. No real funds move.
- The supplier network (Suppliers A–C) and their automatic replies.
- Marketplace connections. No channel API is connected; orders are recorded in EcomMind.
- Channel fees are published-rate estimates until settlement reports are imported (Phase 3).
- Competitor prices in the demo seed.
- The mandate signature, key and ID shown in the Autonomy panel are placeholders.
- Festival dates marked "Estimated" are estimates until the seller confirms them.
