# Phase 1 data map: where every page gets its numbers

The rule after Phase 1: every number a seller sees comes from stored records through the backend. Sales metrics use one window (the last N full days in India time, ending yesterday). Recommendations come from one engine. Business data is written only by imports, the seller's own actions or the demo seed.

## Shared services (backend)

| Service | File | What it owns |
|---|---|---|
| Metrics | `backend/app/services/metrics.py` | The sales window (`window(days)`, IST, today excluded), totals, by product, by day, by channel (with **Unassigned**), deltas |
| Replenishment engine | `backend/app/services/replenishment.py` | Inbound from undelivered escrow, reorder point = demand over lead time + safety stock (service level, default 95%), order-up-to, supplier choice by landed cost + stockout cost, expired quotes skipped, MOQ respected, unverified suppliers flagged, a `why` on every item |
| Unit economics | `backend/app/services/unit_economics.py` | Net margin per channel, using the same fee model as the Profit Calculator (`src/lib/unitEconomics.ts`): GST included in the price, commission % + fixed fee, shipping (the seller's own rates where set), ₹15 packaging, returns (refunded margin + shipping back); whole-rupee and charm (…9) rounding |
| Profit | `backend/app/services/profit.py` | Every P&L line, computed per stored daily sale and summed; totals, by product, channel and month |
| Channel pricing | `backend/app/services/channel_pricing.py` | A product's price on each channel and the equal-net-margin prices; every change goes through Pricing |
| Payouts | `backend/app/services/settlements.py` | Expected payout per order, compared with imported payout reports |
| Forecasting | `backend/app/services/forecasting.py` | The one demand model: level, trend, weekday and festival effects, ranges and backtests. Used by Insights, Inventory and the replenishment engine |
| Stock | `backend/app/services/stock.py` | Every stock change, stock per location, and bundle stock from components |
| COD and returns | `backend/app/services/cod.py` | Order risk score, pincode rules, confirmations and failed deliveries |
| Agent results | `backend/app/services/outcomes.py` | The outcome of each executed negotiation, restock and reprice, against agent spend |
| Pricing | `backend/app/services/pricing.py` | Guardrails on the net margin of the worst active channel; no price cuts while stock cover is below lead time + safety days |
| Supplier ledger | `backend/app/services/supplier_ledger.py` | Purchase orders, scores and alerts, all derived from escrows joined to negotiations |
| Festivals | `backend/app/services/festivals.py` | Stored per-seller event table; confirmed vs estimated dates the seller can edit |
| Negotiation strategy | `backend/app/services/negotiation.py` | Opens below target, makes planned concessions, cites competing valid quotes, stops at a walk-away price; at autonomy level 2 the strategy goes to approval |
| Agent registry | `backend/app/data/agents.json` (+ `services/registry.py`, `src/lib/agentRegistry.ts`) | The one list of agents and prices, used by the seed, agent calls, the landing page, Overview and the header |
| Limits | `services/ledger.py::limits_out` + `src/components/limits/Limits.tsx` | The daily mandate budget and the wallet micro-payment limit, shown side by side |

## Pages

| Page | Numbers | Recommendations | Records |
|---|---|---|---|
| Overview | `/api/analytics/summary` (metrics window, `limits`), `/api/analytics/daily`, `/api/analytics/inventory`, `/api/marketplaces` (names all 5 channels) | `/api/analytics/recommendations` (replenishment engine + returns, each with a Why panel) | `/api/activity/events`, `/api/festivals` |
| Sales Analytics | summary, daily, `/api/analytics/products`, `/api/analytics/channels` | — | — |
| Profit & Loss | `/api/profit` (period or month, channel, product), fee rates `/api/channel-fees/{channel}` | — | — |
| Payouts | `/api/settlements` | — | payout reports from `/api/imports` |
| AI Insights | `/api/products/{sku}/intelligence`, `/api/analytics/forecast-accuracy` | recommended stock (engine) | — |
| COD & Returns | `/api/cod` | risk score and suggested pincode rules | orders, pincode rules |
| Escrow | `/api/escrows` | — | receipts, disputes, evidence files |
| Agent Activity → Agent results | `/api/agent-roi` | — | — |
| Selling | `/api/marketplaces?days=30` (channel revenue/orders from metrics, Unassigned card), listings, orders, stock movements | price suggestions from `pricing.suggest_price`; `/api/products/{sku}/channel-prices` | `/api/orders`, `/api/stock-movements` |
| Inventory | products; drawer `/api/products/{sku}/intelligence` (includes `replenishment`) | reorder plan `/api/analytics/reorder-plan` (engine), drawer Why panel and ranked quotes | stock movements |
| Supplier Marketplace | `/api/suppliers` (quotes flagged `expired`) | engine pick `/api/analytics/replenishment/{sku}` | `/api/suppliers/performance` (POs, scores) |
| Negotiations | `/api/negotiations/{id}` incl. `strategy`, `strategyStatus` | strategy panel + `POST …/strategy/start` | messages |
| Festivals | `/api/festivals` | per-event discount / stock buffer from stored multipliers | `PATCH /api/festivals/{key}` |
| Business reports | `/api/reports/sales`, `/api/reports/financial`, `/api/reports/inventory`, `/api/reports/supplier` (= performance), price history, activity | — | exports logged in this browser only |
| Wallet | `/api/wallet`, transactions (repeated agent calls grouped) | — | ledger |
| Header notifications | `/api/analytics/notifications` (POs, reorder points, approvals, return risk) | — | read state kept in this browser |
| Users (owner only) | `/api/admin/users` | — | accounts, without demo workspaces |
| Settings | `/api/mandate` incl. `minNetMarginPct`, `serviceLevelPct`, `charmPricing` | — | — |

## Hard-coded data found and what happened to it

| Where | What it was | Now |
|---|---|---|
| `src/data/models.ts` `seedFestivalCalendar` + `rollFestivalDates` | Browser calendar with year-rolled (wrong) dates | Removed. Stored festival table; 2027 dates are Holi 22 Mar, Navratri 30 Sep, Dussehra 9 Oct and Diwali 29 Oct |
| `src/data/models.ts` `seedSupplierHistory`, `calculateSupplierScore` | Invented POs, deliveries, relationship notes, scores | Removed. Derived from escrow ledger |
| `src/store/commerce.ts` `getAiSupplierRecommendation` | Fixed supplier pick with written-out reasons and scores | Removed. Replenishment engine |
| `src/data/models.ts` `seedReportHistory` | Invented export history | Removed |
| `src/data/demo.ts` `SEED_NOTIFICATIONS` | Fixed alerts | Removed. `/api/analytics/notifications` |
| `src/data/demo.ts` `SERVICE_AGENTS` | Duplicate agent list with invented ratings and call counts | Removed. Registry JSON; ratings hidden until real, call counts are real |
| `src/components/ReportsManager.tsx` | Sales/financial reports computed in the browser from a synthetic series: orders = units × 0.92, a fake channel split, blended 11.8% commission, a 4.5% promo line, "Active suppliers: 3 partners", "100% verified" | Server reports on the shared metrics and fee model |
| `src/pages/landing/Features.tsx` | Typed agent prices | Read from registry |
| Selling channel cards | Revenue only from orders placed in-app (₹0 for imported or demo sales) | Channel-attributed sales from metrics |

## Still fixed in code (not business data, or deferred)

- `INITIAL_SIGNED_MANDATE` (`src/data/models.ts`): the mandate ID, public key and signature shown in Autonomy panels are placeholders labelled "DEMO SIGNATURE". Limits and the autonomy level shown alongside them now come from the server.
- Channel fee rates (`backend/app/integrations/marketplaces.py`): published commission % and fixed fees, used as estimates until the seller enters their own rates (`channel_fees` table, edited on Profit & Loss).
- The festival reference calendar (`services/festivals.py::CALENDAR`): reference dates copied into each seller's table, where the seller can edit them.
- The landing page "Live preview with sample data" is generated in the browser and labelled as sample data.
- `src/data/demo.ts` is used only for import sample files and shared types.
