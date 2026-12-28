# EcomMind API (FastAPI, SQLite or Postgres)

## Run it

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                     # then edit SECRET_KEY etc.
uvicorn app.main:app --reload --port 8000
```

In another terminal, from the project root: `npm install` then `npm run dev`.
Vite (port 3000) forwards `/api/*` to this server, so open http://localhost:3000.

The database (`backend/ecommind.db`) and the shared network data (service
agents, suppliers, couriers) are created on first start. Sellers get the
UrbanNest Living sample data only when they press **Load Demo Business** or
use **Demo Login**.

## Tests

```bash
cd backend && python -m pytest -q        # API: auth, GSTIN, places, agent calls, RFQs, escrow, analytics, activity
cd .. && npm test                          # front end, including the browser-side email + GSTIN validators (same cases)
```

The live site runs Python 3.12 with the exact versions in `api/requirements.txt`. `requirements.txt` here
allows a range, so an older Python can quietly install older libraries. Before merging a backend change,
run the tests on the live versions too:

```bash
python3.12 -m venv .venv-live && .venv-live/bin/pip install -r ../api/requirements.txt "pytest>=8,<9"
.venv-live/bin/python -m pytest -q
```

## Configuration (`backend/.env`)

| Variable | Purpose |
| --- | --- |
| `SECRET_KEY` | Signs receipts and hashes session tokens. Use a long random value. |
| `DATABASE_URL` | Defaults to `sqlite:///./ecommind.db`. |
| `COOKIE_SECURE` | `true` when served over HTTPS. |
| `GOOGLE_MAPS_API_KEY` | Google Places (New) key for Business Location autocomplete. Server-side only. Enable "Places API (New)" for the key. Empty = manual entry, saved as unverified. |
| `PLACES_REGION_CODES` | Country filter for suggestions (default `in`). |
| `LOCATION_VERIFICATION_REQUIRED` | `true` = onboarding needs a location picked from suggestions. |
| `EMAIL_VERIFICATION` | `off`, `optional` (default) or `required`. |
| `ADMIN_EMAIL` | The one account that can open the Users page (`/admin`), after signing in with Google. Empty = nobody. |
| `SMTP_*` | Mail server for verification and password reset codes. Gmail needs `SMTP_HOST`, `SMTP_USERNAME` and `SMTP_PASSWORD` (see `.env.example`). If unset, the app says no code was sent. |
| `AGENT_TIMEOUT_SECONDS` | Service-agent calls slower than this fail without charge. |
| `CONNECTION_KEYS` | Encrypts sellers' channel access (Fernet keys, newest first, comma-separated). Without it nobody can connect a channel. |
| `PUBLIC_URL` | This site's address, used for the channels' approval and event addresses. |
| `OPEN_CHANNELS` | Channels every seller can connect, e.g. `shopify,amazon`. Others can be connected by `ADMIN_EMAIL` only, for testing, and the site calls them "File import". |
| `SHOPIFY_*`, `AMAZON_*`, `FLIPKART_*` | EcomMind's own app keys (see `.env.example`). Sellers never enter keys. |
| `WHATSAPP_*` | EcomMind's own WhatsApp number, for confirming risky cash orders (see `.env.example`). |
| `GST_CHECK_KEY` | API key from gstinapi.in, to look sellers' GSTINs up on GST records. Paid, one credit a check: 5 a day for each business, 200 for the site. Empty = format checks only. |
| `COURIER_OPEN` | `true` lets every seller connect their own Shiprocket account (`app/services/shipping.py`). Until then only `ADMIN_EMAIL` can, to test. Needs `CONNECTION_KEYS`. |
| `CRON_SECRET` | Bearer token for `/api/cron/*`. |

## Design notes

* **Money** is stored as integer paise. Wallet balance is the sum of the ledger, never a stored number.
* **Email**: any domain that can receive mail (`app/validation/email.py`, mirrored in `src/lib/validation/email.ts`); reserved names such as `example.com` are refused. Accounts are unique on a canonical address. For Gmail that drops dots and `+tag`, so `a.b+shop@gmail.com` and `ab@gmail.com` can't register twice; other providers' addresses are only lower-cased.
* **Passwords**: scrypt with a per-password salt. Sessions are random tokens in an httpOnly cookie; only their hash is stored. Passwords, tokens and request bodies are never logged.
* **GSTIN**: structure, state code, PAN, holder type, entity code, `Z` and the mod-36 check character are validated (`app/validation/gstin.py`). That proves the format only. With `GST_CHECK_KEY` set, a seller can also look it up on GST records in Settings (`app/integrations/gst_records.py`, `app/services/gst_check.py`) and confirm the registration is theirs. A match shows the number is real and active, not that the seller owns it. GSTIN is unique per business, full value only on the owner-only `/api/business/profile`.
* **Agent calls** (`app/services/agent_calls.py`): one row per logical call keyed by `Idempotency-Key`. The counter increment (`calls_served = calls_served + 1`), wallet debit and success mark commit together under `BEGIN IMMEDIATE`. Failed, rejected and timed-out calls are recorded but never charged or counted.
* **RFQs** (`app/routers/rfq.py`, `app/services/negotiation.py`): RFQ and negotiation are persisted before the response. Supplier replies come only from suppliers whose agent auto-responds; others stay "awaiting supplier response". Accepting a deal is a seller action checked against the mandate; it opens an escrow and locks the funds if the wallet covers them.
* **Escrow** (`app/services/escrow.py`, `/api/escrows`): one escrow per agreed negotiation (unique `negotiation_id`). `pending → locked → dispatched → delivered → released`, with `refund` from locked/dispatched and `cancel` from pending. Locking re-checks wallet balance, per-order and daily mandate limits. Every transition is a compare-and-set `UPDATE … WHERE status = …` under `BEGIN IMMEDIATE`, and a partial unique index on `wallet_txns (ref, kind)` makes a second lock, release or refund entry impossible. Ledger: lock `-amount`, release `0` (`gross_amount` = amount paid out of escrow), refund `+amount`. A goods receipt stores units received and units passed; only passed units go into stock. Settling pays for those and refunds the rest. A dispute puts the payment on hold until the seller records what was agreed; without one, it settles when the dispute window ends.
* **Repricing** (`app/services/pricing.py`): `POST /api/products/{sku}/price` and the all-or-nothing `POST /api/products/prices` are the only ways a price changes. Each change is checked against the mandate (net margin floor on every channel at that price, ±max change band, max discount; festival markdowns use the discount cap as their band; agent changes also need `pricingMode = autonomous`). Failing changes return `409 needs_approval` with the safeguard results and apply only with the signed-in seller's explicit approval, recorded as an override. Every applied change writes a `price_changes` row (old/new price, reason, source, actor, margin, safeguards) via a compare-and-set on the old price. Pricing rules live in the mandate (`PATCH /api/mandate`).
* **Marketplace orders** (`app/services/orders.py`, `app/integrations/marketplaces.py`): listings (`/api/listings`) link a product to a channel and sell from its stock, so all channels share one stock pool. A listing uses the product's price unless it has its own (`marketplace_listings.price`). `POST /api/orders` (Idempotency-Key) takes stock with `UPDATE … SET stock = stock - q WHERE stock >= q`, so concurrent orders on different channels can't oversell. Every stock change (opening stock, sale, cancellation, return, supplier delivery, adjustment) writes a `stock_movements` row. Orders add to `sales_daily` (and `return_stats` when a pincode is given); cancellations reverse them. No marketplace API adapter exists yet, so channels report `not_connected` and orders are recorded in EcomMind.
* **Couriers** (`app/services/shipping.py`, `app/integrations/shiprocket.py`, `/api/shipping`): bookings run on the seller's own Shiprocket account and cost real money. An order has at most one standing parcel (`shipments` unique on `open_key`). Each step is saved before its request leaves, and an unclear answer is looked up before anything is sent again, so nothing is charged twice. The price is checked again before booking and never exceeds the one agreed to. The mandate's order limit and daily budget apply. The real charge replaces the estimate on the order and in Profit & Loss. Webhooks only trigger a look; their contents are never trusted. Shiprocket has no test mode, so tests use `tests/fake_shiprocket.py`.
* **Profit** (`app/services/profit.py`, `GET /api/profit`): P&L lines are worked out per stored daily sale, rounded to paise there and summed, so totals and breakdowns always agree. Fee rates come from `channel_fees` when the seller has set them (`PUT /api/channel-fees/{channel}`), otherwise from `integrations/marketplaces.py`.
* **Channel prices** (`app/services/channel_pricing.py`, `GET|PUT /api/products/{sku}/channel-prices`): modes `single`, `custom` and `equal_margin`. Each channel's change goes through the pricing guardrails with that channel's fees and current price, so one can be queued for approval while the others apply.
* **Payouts** (`app/services/settlements.py`, `GET /api/settlements`): the `settlements` import dataset stores payout lines, matched to orders by channel and marketplace order number. Expected payout uses the fees stored on the order. TCS/TDS differences are shown but never counted in the amount to claim.
* **Agent results** (`app/services/outcomes.py`, `GET /api/agent-roi`): one `agent_outcomes` row per executed negotiation, restock and reprice, refreshed from stored records until final. Only agent-initiated actions are credited.
* **Approval queue & autonomy** (`app/services/approvals.py`, `/api/approvals`): the mandate stores `autonomy_level` (1 advisory, 2 approval-based, 3 restricted autonomous). Purchases, escrow locks and price changes above the mandate, and agent price changes below level 3 or outside autonomous pricing, are queued instead of refused (unless "approval above limit" is off). Approving flips `pending → approved` with a compare-and-set and executes the action in the same transaction, so it runs exactly once; a failed execution rolls back and leaves the item pending with `last_error`. Who decided and when is stored. A partial unique index stops the same proposal being pending twice. Supported actions: `price_change`, `bulk_price_change`, `purchase` (accept a deal, open escrow, lock funds), `restock` (send an RFQ) and `escrow_lock`.
* **Data import** (`app/services/imports.py`, `POST /api/imports`, multipart): the Import Data page and onboarding upload to the same endpoint. CSV files and every matching sheet of an XLSX workbook are parsed and validated on the server; valid rows are upserted into the seller's own tables (products, sales_daily, return_stats, their own suppliers/supplier_quotes and logistics_quotes, mandate), invalid rows are skipped and reported with row numbers. Product price changes from an import are written to price_changes and stock changes to stock_movements; sales imports recompute `avg_daily_sales`. The same file can't be imported twice (SHA-256 per dataset). Imported suppliers never auto-respond, and the network supplier agents keep negotiating from their own quotes.
* **Forecasting** (`app/services/forecasting.py`): level and damped trend × weekday × festival response, with P10/P50/P90 and a 14-day backtest per product. The replenishment engine uses the same fit.
* **Catalogue and stock** (`app/services/catalogue.py`, `stock.py`, `files.py`): variants share a group, a bundle's stock is derived from its components, and every stock change goes through `stock.py`, which keeps the total equal to the sum of the locations. Photos and evidence are stored in the database and served from `/api/files/{id}`.
* **COD and failed deliveries** (`app/services/cod.py`, `/api/cod`): risk score, pincode rules (the longest matching prefix wins) and the failed-delivery queue.
* **Import formats** (`app/services/import_formats.py`, `import_orders.py`): recognises marketplace exports by their headers and remembers the seller's own column matches.
* **Migrations** (`app/migrations.py`): additive, numbered, never drop data.
