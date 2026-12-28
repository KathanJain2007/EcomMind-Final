# EcomMind

> **Note:** `docs/EcomMind-architecture.pdf` (and the `.png` beside it) is historical. It says there is no
> backend, and there is one. Trust the code, this file and [backend/README.md](backend/README.md).

An autonomous commerce agent for e-commerce sellers: it forecasts demand, buys
data from paid service agents, negotiates restocks with supplier agents and
works inside a spending mandate the seller sets.

* `src/` — React 19 + Vite + Tailwind/shadcn front end
* `backend/` — FastAPI API, on SQLite locally and Postgres when hosted ([backend/README.md](backend/README.md))
* `desktop/` — the Mac and Windows app ([desktop/README.md](desktop/README.md))

Rules for anyone changing the code, people or coding agents: [CLAUDE.md](CLAUDE.md).

## Quick start

```bash
# 1. API
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000

# 2. Web app (new terminal, project root)
npm install
npm run dev            # http://localhost:3000 — /api is proxied to :8000
```

Sign up with any email address (or Google), or use **Try the live demo** to explore the
UrbanNest Living sample business. Wallet funds are simulated top-ups; the
ledger, escrow and mandate checks run for real on the backend.

## Hosting on Vercel

The site and API deploy together as one Vercel project. `vercel.json` builds the front end and sends
`/api/*` to the FastAPI app through `api/index.py`, so sign-in cookies stay on one domain. SQLite stays
the local default; hosted data needs Postgres because a function keeps no files between requests.

Set these in the Vercel project: `DATABASE_URL` (Postgres, added by the Neon integration), `SECRET_KEY`
(long and random) and `COOKIE_SECURE=true`.

### Moving to your own domain

1. Change `SITE_URL` in `src/lib/routeMeta.ts`. Every page, `sitemap.xml` and `robots.txt` use it.
2. Change `siteUrl` in `desktop/package.json`, then build and publish a new desktop version. Installed
   apps keep opening the old address until they're updated, so keep it working.
3. Add the domain in Vercel, and set `FRONTEND_ORIGIN` if it's used there.
4. Add the new address to the Google sign-in client's authorised JavaScript origins.
5. Redirect the old address's pages to the new one. Leave its `/api` and `/desktop-login` alone while
   older desktop apps are in use.

### Scheduled agent runs

`vercel.json` has a cron entry that calls `GET /api/cron/agent-runs` every day at 03:30 UTC (09:00 IST).
Set `CRON_SECRET` (long and random) in the Vercel project. Vercel sends it as a bearer token, and
without it the endpoint refuses every call. Each run checks every business that has products (demo
accounts are left out). It restocks low items from the cheapest valid supplier quote and reprices
from competitor prices. What it may do on its own follows the seller's autonomy level: level 1 only
suggests, level 2 sends everything for approval, and level 3 acts inside the mandate limits. Sellers
can also press **Run check now** on the Overview page (`POST /api/agent/runs`).

### Live connections to stores

Sellers can connect Shopify, Amazon and Flipkart from **Selling → Connections**. Meesho and Instagram use file import.

1. Register EcomMind as an app with the channel. Use `https://<site>/api/channels/<channel>/callback` as the address it
   returns to. For Shopify, also set the three privacy webhooks to `https://<site>/api/channels/shopify/events`.
2. Add `CONNECTION_KEYS`, `CRON_SECRET` and the channel's app keys in Vercel (`backend/.env.example` explains each), then redeploy.
3. Sign in as `ADMIN_EMAIL` and connect a test store. Nobody else can connect the channel yet.
4. Once the channel has approved EcomMind, add it to `OPEN_CHANNELS`. The site then says "Live sync" for it.

`GET /api/cron/channel-sync` syncs whatever is due, stops before the 60-second limit and picks up where it left off, so
anything that sends `Authorization: Bearer <CRON_SECRET>` can call it. `vercel.json` calls it once a day at 21:30 UTC
(03:00 IST), the most the Hobby plan allows. On Pro, change the schedule to `*/5 * * * *`. In between, stores also
sync when the seller opens Connections or presses **Sync now**, when stock changes, and when Shopify sends an event.

### Confirming cash orders on WhatsApp

Off until all of this is done. Sellers turn it on themselves in **COD & Returns**.

1. At Meta: verify the business, create an app with WhatsApp, add a phone number that isn't used in the WhatsApp app, and
   add a payment method. Meta bills **you**, the site's owner, for every delivered message, not the sellers. Its India
   price from 1 October 2026 is ₹0.115 a utility message before tax. Each seller's monthly limit is ₹500 at most.
2. In WhatsApp Manager create the template `cod_order_check`, category **Utility**, with **named** variables `shop`, `item`
   and `amount`, no header, and two quick-reply buttons. Submit both languages and wait for approval:

   | | English (`en`) | Hindi (`hi`) |
   |---|---|---|
   | Body | Hello from {{shop}}. You ordered {{item}} and chose to pay {{amount}} in cash on delivery. Please tell us if we should send it. | नमस्ते, यह संदेश {{shop}} की ओर से है। आपने {{item}} ऑर्डर किया है और डिलीवरी पर {{amount}} नकद देना चुना है। कृपया बताएं कि हम इसे भेजें या नहीं। |
   | Footer | Sent through EcomMind. Reply STOP to end messages. | EcomMind के ज़रिए भेजा गया। बंद करने के लिए STOP लिखें। |
   | Buttons | Confirm, Cancel | पुष्टि करें, रद्द करें |

   The wording is also in `backend/app/integrations/whatsapp.py`, for the preview. Change both together.
3. In Vercel add `WHATSAPP_TOKEN` (a permanent system-user token), `WHATSAPP_PHONE_ID`, `WHATSAPP_APP_SECRET` and
   `WHATSAPP_VERIFY_TOKEN` (any long random text), plus `SECRET_KEY`, `CONNECTION_KEYS` and `CRON_SECRET` if they aren't there yet. Redeploy. Changing
   `SECRET_KEY` later makes EcomMind forget who replied STOP.
4. In the Meta app set the webhook to `<your address>/api/whatsapp/events` with the same verify token, and subscribe to **messages**.
5. Sign in as `ADMIN_EMAIL`, send yourself a test from COD & Returns and tap both buttons. Then set `WHATSAPP_OPEN=true` for everyone.

Shopify orders also need Shopify's approval to read customers' phone numbers (protected customer data). Set
`WHATSAPP_SHOPIFY_PHONES=true` after that.

`GET /api/cron/whatsapp` sends what is due. `vercel.json` calls it once a day at 05:30 UTC (11:00 IST), which is all the
free Vercel plan allows, and it also runs when a seller records an order or opens COD & Returns. For reminders after 12 hours to be on time,
call it every 10 to 15 minutes with `Authorization: Bearer <CRON_SECRET>`, from Vercel Pro or another scheduler.

### Booking couriers with Shiprocket

Each seller uses their own Shiprocket account and wallet, in **Selling → Shipping**. EcomMind needs no Shiprocket keys of its own.

1. In Vercel, `SECRET_KEY`, `CONNECTION_KEYS`, `PUBLIC_URL` and `CRON_SECRET` must be set. Leave `COURIER_OPEN` off for now.
2. In Shiprocket, add a pickup address and some money, then create an API user under **Settings → Additional Settings →
   API Users** with the modules Orders, Shipments, Courier and Settings.
3. Sign in to EcomMind as `ADMIN_EMAIL`, connect that API user and book one prepaid and one cash parcel. Shiprocket has no
   test mode, so **both cost real money** until you cancel them. In Shiprocket, check the address, weight and cash to collect.
4. Set `COURIER_OPEN=true` and redeploy to open it to every seller.

`GET /api/cron/courier` finishes bookings and follows parcels. `vercel.json` calls it once a day (13:00 IST), and it also runs when a
seller books or opens the Shipping tab. For faster tracking, sellers can turn on **Live updates**, or call it every 15 to 30 minutes from Vercel Pro or another scheduler with
`Authorization: Bearer <CRON_SECRET>`.

Addresses are typed by the seller. Filling them in from Shopify orders needs Shopify's approval to read customer names and addresses first. EcomMind doesn't mark Shopify orders as shipped in Shopify yet.

## Tests

```bash
(cd backend && python -m pytest -q)
npm test
npm run lint
npm run build
```

## Landing page

The signed-out experience lives in `src/pages/landing/`. `/` is the page itself and
opens first for everyone, signed in or not; `/login` and `/register` keep their URLs and open the same
page with the matching form in a dialog. Pricing, About, Contact, Privacy, Terms, Data & Security and
Download are in `src/pages/public/`.

* **First paint** — `npm run build` writes the hero into `index.html` as static HTML and gives
  every public route its own `<head>` and a `sitemap.xml` (`scripts/seoPlugin.ts`, titles in
  `src/lib/routeMeta.ts`, hero words in `src/pages/landing/heroCopy.ts`). The inline script in
  `index.html` is allowed by its hash in `vercel.json`; `scripts/inlineScript.test.ts` fails if
  the two drift apart.

* **Structure** — `Landing` holds the header, ambient background and dialog, and renders `Hero`
  straight away. `Sections` (How It Works, `LivePreview`, `Features`, `Autonomy`, Who It's For,
  Pricing, `Faq`, `FinalCta`) is a lazy chunk, and `LivePreview` loads separately just before it scrolls in.
* **First screen** — `heroMotion.ts` runs one `requestAnimationFrame` loop that shares a smoothed
  pointer position with the blobs and spotlight in `HeroAmbient.tsx`. It sleeps when
  the pointer rests and stops when the hero is off screen or the tab is hidden.
* **Background** — `BackgroundDecor.tsx` holds the floating ₹ coins, profit pill, bars and graphs. They
  are decorative and sit behind the content.
* **Scroll reveals** — `Reveal.tsx` keeps one shared `IntersectionObserver` (threshold 0.2). An
  element gets `.is-visible` once and is then dropped. Stagger comes from the `--lp-delay` CSS
  variable, and only `opacity` and `transform` animate.
* **Timeline** — `HowItWorks` registers its container with the same observer. `.is-visible` scales
  the connecting line (horizontal from 1024px, vertical below) and fades in each step.
* **Sample data** — `sampleData.ts` is a pure, seeded generator (mulberry32), so the same seed
  replays the same numbers; see `sampleData.test.ts`. It makes no API calls, and every figure in
  the preview comes from it.
* **Chart updates and pausing** — the Web Animations API slides the recharts track left by one
  interval every 2.5 seconds. When that ends, the next point is added and the slide restarts in
  the same frame, so React only renders once per tick. `useLiveActive` pauses the slide and the
  other widgets' timers when the panel is off screen or the tab is hidden.
* **Reduced motion** — with `prefers-reduced-motion: reduce`, content is visible without reveals,
  blobs, parallax and bouncing stop, and the preview shows static sample values.
* **Authentication** — `AuthDialog` (Radix Dialog) renders the existing `Login` and `Register`
  pages through the router outlet, so their forms, validation, API calls and redirects are the
  ones in use. CTAs call `useAuthCta()`, which navigates to the right route. "Try the Live Demo"
  passes `startDemo` in the route state, and `Login` then runs its own Demo Login handler.
