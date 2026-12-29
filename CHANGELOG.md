# Changelog

## Courier booking and shipping labels (2026-12-28)

Second part of Phase 6. Built and tested against a pretend Shiprocket. No real courier has been booked yet: Shiprocket has no test mode, so that needs an account and costs money.

### Added
- **Shipping tab on the Selling page**: a seller connects their own Shiprocket account, compares live prices, books a courier, prints labels (one or several) and cancels before pickup. For Shopify, Instagram and recorded orders; Amazon, Flipkart and Meesho give their own labels. Closed to sellers until the site's owner opens it (`COURIER_OPEN`). Demo workspaces can't book.
- **Nothing is booked without the seller confirming the price.** Booking several orders shows the total first. If the price has gone up since, nothing is booked. The mandate's order limit and daily budget apply; above them the booking waits for approval.
- **An order can't be charged twice**: a double click, a lost answer or a server that stops halfway is looked up at Shiprocket before anything is sent again.
- **Cash orders the customer hasn't confirmed can't be booked** unless the seller chooses to send them anyway.
- **Tracking moves orders** to dispatched, delivered or sent back. Failed deliveries reach COD & Returns. Late or repeated updates change nothing.
- **Packed weight and size** on products, asked for when missing.
- **Migration 18** adds the courier account, the parcels and the new columns. Account deletion and export cover them.

### Changed
- **The real courier charge replaces the shipping estimate** on the order and in Profit & Loss, including after the courier weighs the parcel again.
- An order with a booked courier can't be cancelled until the courier is. One cancelled on its store warns the seller.
- Courier rates on AI Insights are labelled as sample rates.
- The page footer says wallet and escrow payments are simulated, since couriers are paid with real money.

### Privacy
- The customer's name, address and number are typed by the seller, kept encrypted and deleted once the courier is booked, or after 30 days. The Privacy page says so.

## GSTIN checks on GST records (2026-12-28)

First part of Phase 6. Tested against a pretend lookup service: no real GSTIN has been looked up yet, because that needs an account and key at gstinapi.in.

### Added
- **"Check GST records" in Settings** looks up the seller's GSTIN and shows whether it is active, the registered names and the taxpayer type. The seller then confirms that the registration is theirs. Off until `GST_CHECK_KEY` is set.
- **A cancelled, suspended or unknown number is said plainly** and can't be confirmed. Changing the GSTIN clears the old result. If the service doesn't answer, nothing changes.
- **Limits, because each check is paid for:** 5 a day for each business and 200 a day for the site. Demo workspaces can't check.
- **Migration 17** adds the result to the business. Account deletion and export cover it.
- **`docs/gst-invoice-rules.md`**: the GST invoice rules EcomMind will follow, with official sources, and 16 questions for an accountant. No invoice is built until they are answered.

### Changed
- Sign-up, FAQ and Privacy wording: entering a GSTIN checks its format only, and a lookup happens only when the seller asks. Only the GSTIN is sent.

## Cash orders confirmed on WhatsApp (2026-12-28)

Built and tested against a pretend WhatsApp. No real message has been sent yet: that needs a verified business, a number and an approved template at Meta.

### Added
- **COD & Returns can ask the customer on WhatsApp** whether they still want a risky cash order, in English or Hindi, with Confirm and Cancel buttons. Off until the seller turns it on, and closed to sellers until the site's owner opens it (`WHATSAPP_OPEN`).
- **Only customers who agreed are messaged**, and only for Shopify orders and orders recorded by the seller. Amazon, Flipkart and Meesho customers never are. STOP ends messages from every shop.
- **Confirm releases the order. Cancel goes to the approval queue**, unless the seller turned on automatic cancelling. No answer brings one reminder after 12 hours, then the order returns to the seller. Silence never cancels.
- **Limits:** sending hours, messages a day and cost a month. When one is reached the order comes back to the seller with the reason.
- **Results:** messages, answers and estimated cost, and return rates with and without a confirmation once 30 finished orders of each kind exist.
- **A test message** to the seller's own number, which isn't kept.
- **Migration 16** adds the WhatsApp tables. Account deletion and export cover them.

### Privacy
- A customer's number is kept only for an order that is asked about. It is encrypted, shown and exported as its last four digits, never logged, and deleted 30 days after the order closes. The Privacy page says so.

## Live connections to Shopify, Amazon and Flipkart (2026-12-28)

Built and tested against copies of each channel. No real store has been connected yet: that needs EcomMind to be registered with each channel.

### Added
- **Connections tab** on the Selling page: connect a store, see its last sync and any error in plain words, sync now, link items, settle differences and disconnect. Each seller approves access on the channel's own page.
- **Orders arrive by themselves** with cancellations, returns and refunds. An order that arrives twice, or was already imported from a file, is recorded once. Orders placed before connecting never change stock.
- **"Update my store"**, off until the seller turns it on. Stock is sent after every change. Prices follow the mandate, autonomy level and approvals.
- **Items are matched by SKU.** Anything unmatched waits for the seller to link it; products are never created or merged silently.
- **Oversold orders are flagged** when the last unit sells in several places at once, with a "Take from stock" button for after a restock.
- **Amazon:** settlement reports arrive in Payouts without uploads and never count twice, stock in Amazon's warehouse is kept apart from the seller's own, and Amazon's fee estimates replace the default rate and say so.
- **A daily scheduled sync** at `/api/cron/channel-sync`, and Shopify's privacy webhooks.
- **Migrations** add the connection tables. Account deletion and export cover them; exports never include access tokens.

### Changed
- **Each channel says "Live sync" or "File import"** on the homepage, FAQ, Data & Security and Selling page, from what the server has switched on (`OPEN_CHANNELS`). Until a channel approves EcomMind, only the site's owner can connect it, to test.
- **Privacy and Data & Security** say what is read from a connected store and how access is protected.
- **COD risk isn't scored** for channels that don't give a pincode (Amazon and Flipkart).
- **A partial refund in a settlement** lowers the expected payout, so it no longer looks like money owed.
- Environment variables hold only EcomMind's own app keys. The old `AMAZON_SP_API_*`, `FLIPKART_APP_*` and similar names were never used and are gone.

Flipkart's settlement reports still have to be uploaded: Flipkart offers them only through a paid partner service.

## Homepage that leads with payout checks, and a Help page (2026-12-28)

### Added
- **Help page** at `/help`: download a settlement report from Amazon, Flipkart or Meesho, import products and orders, read the payout results, set limits and delete your data. Amazon's menu names were checked against its own help page. Flipkart's and Meesho's couldn't be, and say so.
- **"In preview" section** on the homepage for the agent marketplace, supplier negotiation, wallet and escrow. It says these use simulated money and simulated supplier replies.
- **Real screenshots** of Payouts, Profit & Loss and COD & Returns from the demo, marked as sample data.

### Changed
- **The homepage opens with finding money marketplaces owe the seller**, then restocking and profit. Payout checks, profit after every fee, the restock plan, COD risk and festival planning come first. The About and Pricing pages, the page titles and the share image follow.
- **The site's address is set once**, in `src/lib/routeMeta.ts`. `index.html` and `robots.txt` are filled in from it when the site is built, and a test checks the desktop app's copy matches. The address itself hasn't changed.

### Fixed
- **Payout reports whose column title includes its sum**, such as "Bank Settlement Value (Rs.) = SUM(I:Q)", are now recognised.
- **Data & Security describes password storage correctly**: scrypt, with PBKDF2-SHA256 only where a server doesn't have it.

## The same figure on every page (2026-12-27)

Seven places showed one measure with two values, or gave it the wrong name.

### Changed
- **Festival stock, price-change estimates and restock results use the forecast**, not the daily sales typed in for the product. Festival stock uses the forecast for a day with no festival (`normalDaily`), so an event isn't counted twice.
- **Sales on each marketplace listing** cover the last 30 full days and come from the same records as the channel cards, so the rows add up to them. They used to count only orders recorded one by one in EcomMind.
- **The demo's Wireless Earbuds cost ₹210**, not ₹780, because the demo's suppliers quote ₹189 to ₹198. The demo's profit is higher as a result. Sellers' own products aren't affected.

### Fixed
- **Reorder plan button and panel** show the same count: products to order now, leaving out restocks already under way.
- **"Recommended stock" on AI Insights** is the reorder plan's order-up-to amount. It had a formula of its own.
- **Revenue in Business reports** and its sales export cover full days, like the Overview. They used to include today.
- **The Overview's restock advice** says gross margin at risk. It called the same amount sales.

## One answer for stock cover, and honest price reasons (2026-12-27)

Inventory said the demo's LED Desk Lamp was Critical with 4 days of stock while the reorder plan said it was fine, because each worked out demand and cover its own way.

### Changed
- **The reorder plan is the only source** for expected daily sales, days of cover, run-out date and stock status (`backend/app/services/replenishment.py`). Inventory, the Overview, low-stock alerts, reports, exports and price suggestions all read it.
- **Both facts are shown:** "X days on hand" and "Y days including N on the way".
- **Status follows the plan.** Critical means order now. Low Stock means order soon, or 7 days or less on hand. A bundle takes the shortest cover and worst status of the products inside it.
- **The plan is worked out once per request**, with a fixed number of database queries however many products there are.
- `/api/products` returns `forecastDaily`, `inbound`, `onHandCoverDays`, `coverDays` and `stockoutDate` in place of `coverageDays`. `/api/analytics/inventory` and the summary's `needsAttention` are gone; the Overview counts from the product list.

### Fixed
- **"Covered for the next 30 days"** in the reorder plan was untrue for some products. It now says "N products don't need ordering yet" and shows the units on the way in each row.
- **AI Insights shows the real reason for a suggested price.** It always said "About 2% above the cheapest channel", even when the price was held because stock was short.
- **"Gross margin" beside the suggested price was a net margin.** It's now labelled that, with the channel it applies to.
- **"At Reorder Point" in the inventory report** always showed 0. It now counts the products to order now.

## Commission depends on the price (2026-12-27)

Amazon charges no referral fee on most products sold at ₹1,000 or less, and Flipkart none below ₹1,000. EcomMind charged one flat rate at every price, so it understated profit on cheaper products.

### Changed
- **Commission follows the selling price** in profit, price floors, suggested prices, channel prices, the Profit Calculator, new orders and imported orders. The rule is one function, `commission_rate` in `backend/app/services/unit_economics.py`, mirrored in `src/lib/unitEconomics.ts`. Both are tested against the same cases (`src/lib/feeCases.json`).
- **Default limits:** Amazon 0% up to and including ₹1,000, then 14.5%. Flipkart 0% below ₹1,000, then 12%. Rates a seller saved earlier now get the channel's limit too, until they change it or switch it off.
- **Meesho's default commission is 0%** (it was 1.5%), as Meesho's own pricing page says.
- **Prices that keep a margin can be two ranges**, because ₹1,009 can earn less than ₹999. Suggested and equal-margin prices are checked again after rounding and never land in the gap between them.
- Recorded orders and their expected payouts keep the fees they were saved with. Past profit uses today's fee rates, as before, so it changes.

### Added
- **A limit per channel** on the Profit & Loss page, which can be changed or switched off, and **a commission per listing** under Selling / Marketplaces for products that don't follow the rule, such as Flipkart fashion at 0%.
- **When each default was last reviewed**, beside the rate. Instagram's 5% hasn't been confirmed, and the page says so.
- Migration 14: `channel_fees.zero_commission_upto` and `marketplace_listings.commission_pct`.

## Clean baseline and project rules (2026-12-27)

### Added
- **`CLAUDE.md`**, the rules every change follows, and the four checks to run.

### Fixed
- **Two account deletion tests** stopped with an error on the library versions the live site uses. SQLAlchemy 2.1 no longer names the type of a JSON column. What the tests check is unchanged, and no app code changed.
- **Stale documents.** Sign-up accepts any email domain, not only Gmail. The architecture PDF is marked as historical. The landing page notes describe the current page.

## Ready to send email (2026-12-26)

### Changed
- **Gmail needs only three settings:** `SMTP_HOST`, `SMTP_USERNAME` and `SMTP_PASSWORD`. The app password works however it is pasted.
- **Sign-up emails a code only when it will ask for it** (`EMAIL_VERIFICATION=required`).
- **Password reset requests are limited** to 20 an hour from one network.

### Fixed
- **The mail server's certificate is checked** before the password is sent to it.
- **A mistyped mail password** no longer breaks sign-up. The reason for a failed email is logged, without the address.

## Download the app from the dashboard (2026-12-25)

### Added
- **Download desktop app** at the bottom of the sidebar and in the profile menu, for signed-in sellers on Mac and Windows. They're hidden on phones and inside the desktop app itself.

## Desktop app (2026-12-25)

### Added
- **EcomMind for Mac and Windows** (`desktop/`). The website in its own window, with menus and shortcuts, a remembered window size, an offline screen and update checks.
- **Google sign-in in the app.** It opens the normal browser and comes back with a one-time code. Confirming an account deletion with Google works the same way.
- **Download page** at `/download`, linked from the header and footer. It shows "Coming soon" until an installer is published, then offers it by itself.
- **Download for Mac or Windows** on the main page, shown on computers.

## Main page always opens first (2026-12-25)

### Changed
- **The website's address always opens the main page,** the same for everyone. Signed-in sellers used to be sent straight to the dashboard or the setup form. Sellers who are set up get "Open dashboard" in the header; anyone who left setup unfinished can still sign in, sign up or open the demo from there.

### Fixed
- **Back on the first setup step** goes to the main page. It used to lead straight back to the same form.

## Delete my account (2026-12-25)

### Added
- **Delete my account**, in Settings. It first shows that all data will be erased and what that covers, then asks "Are you sure you want to delete your account?". To confirm, the person types their email and enters their password, or picks the same Google account.
- **What it does.** Erases the account, the business and every record in it straight away, clears the email from the sign-in attempt log, and signs out every device. Demo workspaces don't have it; they are deleted on their own within 24 hours.
- **Download my data.** A ZIP of CSV files, offered before deleting. Photos and dispute files aren't included.
- **Tests.** `backend/tests/test_account.py` puts a row in every table that belongs to a business, deletes the account and checks that nothing is left and that another seller's data is unchanged. It fails if a new table is forgotten.

### Changed
- The Privacy, Terms and Data & Security pages describe deleting an account in Settings, and the database provider's short recovery history.

## Users page for the site owner (2026-12-25)

### Added
- **Users page** (`/admin`). Lists everyone with an account: name, email, business, how they sign in, whether the email is verified and when they joined. It has search and pages, and leaves demo visitors out.
- **One person can open it.** The account in the `ADMIN_EMAIL` setting, and only after signing in with Google. Registering that address with a password gives nothing. Everyone else gets "not found", and with no setting nobody can open it.
- **Tests.** `backend/tests/test_admin.py`.

### Changed
- The privacy page says the owner can see account details.

## Phase 4: operations (2026-12-23)

### Added
- **Forecasting v2** (`backend/app/services/forecasting.py`), one model behind every forecast and the reorder plan.
  - Demand level and trend × weekday pattern × festival calendar. The festival effect comes from your calendar and adjusts to how each product really sold during past events.
  - Every forecast has a likely range (P10 to P90) as well as a middle figure (P50).
  - AI Insights shows the measured accuracy of every product. Products with under 4 weeks of sales start from their stated daily sales or their category's average, and say so.
- **Catalogue.** Variants, bundles whose stock is worked out from their components, product photos, and an HSN code and GST rate per product. The GST rate feeds profit, prices and expected payouts.
- **Stock locations.** Your own warehouse, FBA and Flipkart fulfilment, with transfers between them. A marketplace's warehouse only serves that marketplace's orders.
- **COD & Returns page** (`/cod`). A risk score with its reasons for each order, prepaid-only or confirm-first rules by pincode, orders waiting for confirmation, and a queue of failed deliveries.
- **Escrow v2.** Record what arrived and what passed your check. The supplier is paid for units that passed and the rest is refunded. Disputes with evidence files, and automatic settlement when the dispute window (1 to 30 days, 5 by default) ends.
- **Import.** Match the columns of any CSV or Excel file yourself; EcomMind remembers the match for files with the same columns. New order and return datasets, and readers for Amazon, Flipkart, Meesho and Shopify exports.
- **Demo data.** Three cash and prepaid orders, a pincode rule, stock at FBA, a bundle and a delivery with short and damaged units.
- **Tests.** `backend/tests/test_phase4.py` and `src/lib/catalogue.test.ts`.

### Changed
- Only units that pass your check are added to stock when a delivery is recorded.
- A bundle's stock is never counted as extra inventory value.

### Limits
- **Forecast accuracy on the demo data did not improve.** The day-by-day backtest averages 74%, the same as the old method, and Wireless Earbuds is still at 66%. The demo's daily sales are random by up to ±45%, which no method can predict. What improved is totals when sales are rising or falling: in simulations, 30-day forecasts for fast-growing products came in about 9% low, down from 25%, and for falling products about 9% high, down from 20%.
- The likely range is meant to hold 8 times in 10. In simulations it held between 7 and 9.5 times in 10, least often when demand was falling or wandering.
- Flipkart and Meesho export columns could not be confirmed from official documentation, and Amazon's and Shopify's only partly. If a file isn't recognised, match its columns yourself.
- Imported orders never change stock. They raise recorded sales only up to what the orders add up to, so nothing is counted twice.
- The risk score is a rule of thumb, not a probability.
- 2026 dates for Big Billion Days and the Great Indian Festival are marked as estimates.

### Still simulated
- All money, including escrow payments and refunds.
- Suppliers, couriers and marketplaces. EcomMind doesn't contact customers, couriers or suppliers: you record what they said.
- Stock locations are your own records; nothing is read from FBA or Flipkart.

## Phase 3: profit and pricing (2026-12-23)

### Added
- **Net profit.**
  - Net profit = revenue − GST − commission − fixed fees − shipping − packaging − returns and failed deliveries − product cost.
  - One service (`backend/app/services/profit.py`) feeds Overview, Sales Analytics, the financial report and the new P&L page, so a period shows the same figure on each.
- **Profit & Loss page** (`/profit`). Any period up to 365 days or a calendar month, filtered by channel and product, broken down by channel, product and month, with CSV export.
- **Your own fee rates.** Commission, fee per order and shipping per unit can be set for each channel on the P&L page. They replace the estimates in profit, channel prices, guardrails and new orders.
- **Channel prices** (Selling → Channel prices).
  - One price everywhere, a price per channel, or **equal net margin**, which works out each channel's price from its own fees.
  - The mandate's margin floor, price band and discount cap are checked for each channel separately. A channel that needs approval doesn't hold up the others.
  - Festival markdowns also reach channels that have their own price.
- **Payouts page** (`/payouts`).
  - Imports marketplace payout reports: CSV, Excel, or Amazon's tab-separated settlement file.
  - Compares each payout with what the order should have paid, and flags fee overcharges, unexplained short payments, overdue payouts and TCS/TDS differences. Claims export as CSV.
- **Agent results** (Agent Activity → Agent results). Each executed negotiation, restock and reprice has an outcome, shown next to what the agents charged. Negotiation savings are recorded amounts; stockouts avoided and margin changes are labelled estimates, each with its working.
- **Demo data.** 27 sample orders with payout reports, a past reprice and agent deals. "Reload Demo" recreates the same set.
- **Tests.** `backend/tests/test_phase3.py` and `src/lib/finance.test.ts`.

### Changed
- **Overview "Estimated Profit" is now "Net Profit"**, with gross profit underneath. The figure is lower because it now includes GST and every fee.
- **Returns cost more than before.** A returned unit now loses its margin (the sale is refunded) and pays shipping back. Net margins and floor prices shift slightly everywhere, including the Profit Calculator.
- Sales Analytics shows net profit and net margin per product and channel.
- A smaller loss than last period now counts as an improvement.
- The landing page screenshot shows the new Overview.

### Limits
- Product cost, return rates and fee rates are today's values applied to the whole period; their history isn't stored.
- Payouts match on the marketplace's order number, so orders need that number recorded.
- Only Amazon's settlement columns were confirmed against official documentation. Flipkart and Meesho reports are read by common column names and need testing with real files.

### Still simulated
- All money. The P&L and Payouts pages only report; nothing is paid, collected or claimed.
- Marketplace connections. Payout reports are files you upload, and channel prices have to be changed in your seller account too.
- Fee rates are published estimates until you enter your own.
- The demo's orders, payout reports and agent deals.

## Phase 2: landing page, public pages, path routes, SEO and sign-up (2026-12-10)

### Added
- **New hero.**
  - Outcome headline: "Restock before you run out. Price for real profit."
  - A subhead that says what the agent does.
  - Two calls to action: **Try the live demo** (opens the demo in one click) and **Create free account**.
  - A real screenshot of the Overview from the demo workspace (640/1280/1920 px WebP).
- **Pricing.**
  - The **Growth Plan** is ₹0 during early access.
  - Specialist-agent prices per call come from the agent registry (`backend/app/data/agents.json`), the same file the wallet charges from.
  - Shown on the landing page and at `/pricing`. The FAQ price range is computed from the registry too.
- **Public pages.**
  - `/about`, `/contact`, `/privacy`, `/terms` and `/security` (Data & Security).
  - Privacy and Data & Security are written with India's DPDP Act in mind: purposes, consent, processors, retention, the seller's rights, grievances and breach notice.
  - A **What is simulated** note sits on Data & Security and in a new site footer on every public page.
  - The contact address (kathan2007jain@gmail.com for now) lives in `src/lib/siteConfig.ts`; `VITE_CONTACT_EMAIL` overrides it at build time.
- **Path routes.**
  - `BrowserRouter` replaces hash routes. `/` is the landing page and the dashboard moves to `/overview`.
  - Old `#/` links are rewritten before the app starts (`src/lib/hashRedirect.ts`), and `/welcome` redirects to `/`.
  - `vercel.json` rewrites app routes to the app and public pages to their prerendered HTML.
  - Unknown paths get the 404 page, both static and in-app.
- **SEO.**
  - Per-route titles, descriptions, canonical URLs, Open Graph and Twitter tags (`src/lib/routeMeta.ts`).
  - The build writes a static `<head>` for every public route plus `sitemap.xml` (`scripts/seoPlugin.ts`).
  - `robots.txt` points to the sitemap, and `/og-image.png` is a 1200×630 image built from the real Overview.
  - SoftwareApplication JSON-LD sits on the home page.
  - Signed-in pages and the sign-in forms are `noindex`.
- **Sign-up.**
  - Any email domain is accepted. The emailed 6-digit code proves ownership.
  - Gmail keeps its dot and +tag rules, and googlemail.com counts as the same inbox. Reserved test domains (example.com, .test, .invalid) are refused.
  - Google sign-in accepts any account whose email Google has verified.
- **"I'll add it later"** for the GSTIN in onboarding; it can be added any time in Settings → Business profile.

### Changed
- **Intro splash removed.** The full-screen video, its boot script and the three intro videos (about 11 MB) are gone.
- **Logo artwork.** The auth panel's logo is drawn as markup with the "EcomMind" casing, replacing the video that read "ECommind".
- **Landing page speed (Lighthouse mobile, local production build).**
  - Performance 86 → 99, Accessibility 93 → 100, Best Practices 100, SEO 100. FCP 0.9 s, LCP 2.1 s, CLS 0.
  - How it was done:
    - Fonts are self-hosted.
    - The first screen is written into `index.html` at build time, so it paints before any JavaScript.
    - The app shell and the auth forms load on demand.
    - An inline script, allowed by its hash in the CSP, applies the saved theme before first paint.
- The password strength meter on sign-up and password reset (already present) now refers to your email, not your Gmail.
- Sample GSTINs appear only in development builds and the demo; the GSTIN placeholders no longer show a real-looking number.
- Header links to Pricing, Data & Security and About. Signed-in visitors see **Open dashboard** instead of **Sign in**.
- Every page sets its own browser-tab title.

### Still simulated
- All money: the wallet, top-ups, escrow, agent payments and supplier payouts. No real funds are held or moved.
- Marketplace connections (none is live), the supplier network and its replies, and the demo workspace's figures.
- Verification emails need SMTP settings on the server. Production has none yet, so new accounts there are not sent a code until `SMTP_HOST`/`SMTP_FROM` are set and `EMAIL_VERIFICATION=required` is turned on.
- No testimonials, customer logos or usage numbers are shown.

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
