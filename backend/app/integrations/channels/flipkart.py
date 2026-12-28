"""Flipkart, through the Marketplace Seller API v3. Checked against seller.flipkart.com/api-docs on 28 Dec 2026.

EcomMind is a third-party application: the seller approves it on Flipkart's own page. A seller's own (self-access)
application id and secret must never be asked for, as Flipkart forbids sharing them.

Things the API leaves open, and what is done about them:
* Nothing says which seller account a token belongs to, so an account is recognised by its listing ids.
* Orders can't be listed by when they changed. Each sync reads the open orders, those placed since the last one and
  those cancelled since. The step "follow" then asks about orders already here, to see them shipped and delivered.
* An order doesn't say how it is paid or which pincode it goes to, so its COD risk can't be scored.
* Settlement reports are only for paying API partners, so those stay a file upload.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional
from urllib.parse import urlencode, urljoin, urlsplit

import httpx

from ...config import settings
from .base import AccessLost, Adapter, Grant, Item, Line, Link, Order, Page, Push, Pushed, Refused, Return, TryLater, answer, call, paise, soon, when

HOST = "https://api.flipkart.net"
OAUTH = f"{HOST}/oauth-service/oauth"
API = f"{HOST}/sellers"
BEFORE = ["APPROVED", "PACKING_IN_PROGRESS", "PACKED", "FORM_FAILED", "READY_TO_DISPATCH"]
AFTER = ["SHIPPED", "DELIVERED", "PICKUP_COMPLETE"]
SENT = {"PICKUP_COMPLETE", "SHIPPED"}
ARRIVED = {"DELIVERED", "RETURN_REQUESTED", "RETURNED"}
WINDOW = timedelta(days=3)  # a search returns at most 5,000 shipments, so a long period is read in parts


class Flipkart(Adapter):
    id, name, guards_stock, names_account = "flipkart", "Flipkart", True, False
    gives_place = False
    steps = ("returns", "follow")

    # ------------------------------------------------------------------ access

    def configured(self) -> bool:
        return bool(settings.flipkart_app_id and settings.flipkart_app_secret)

    def authorise_url(self, shop: str, state: str, back_to: str, want_price: bool) -> str:
        return f"{OAUTH}/authorize?" + urlencode({"client_id": settings.flipkart_app_id, "redirect_uri": back_to, "response_type": "code",
                                                  "scope": "Seller_Api", "state": state})

    def finish(self, params: Mapping[str, str], raw_query: str, shop: str, back_to: str) -> Grant:
        if not params.get("code"):
            raise Refused("Flipkart didn't send its approval. Start again.")
        g = self._token({"redirect_uri": back_to, "grant_type": "authorization_code", "state": params.get("state", ""), "code": params["code"]})
        g.shop_name = "Flipkart seller account"
        g.items = [l["listing_id"] for l in self._search(Link("", g.access_token, {}), None)["listings"]]
        return g

    def refresh(self, shop: str, refresh_token: str) -> Grant:
        return self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})

    def refresh_early(self) -> timedelta:
        return timedelta(days=7)  # a token lasts about 60 days, so a week leaves room for many tries

    def _token(self, params: dict) -> Grant:
        r = call(self.name, "GET", f"{OAUTH}/token", params=params, auth=(settings.flipkart_app_id, settings.flipkart_app_secret))
        if r.status_code != 200:
            text = r.text.lower()
            if "invalid_client" in text or "bad credentials" in text:  # EcomMind's own keys, which the seller can't fix
                raise TryLater("Flipkart didn't accept EcomMind's own app keys. This is for EcomMind to fix.", 3600)
            raise AccessLost("Flipkart's permission has ended. Connect again.")
        d = answer(self.name, r)
        return Grant(d["access_token"], d.get("refresh_token"), soon(d.get("expires_in")), soon(d.get("refresh_token_expires_in")), d.get("scope") or "")

    # ------------------------------------------------------------------ one call

    def _call(self, link: Link, method: str, path: str, **kw: Any) -> Any:
        url = path if path.startswith("https://") else API + path
        r = call(self.name, method, url, link=link, headers={"Authorization": f"Bearer {link.token}"}, **kw)
        if r.status_code == 401:
            raise AccessLost("Flipkart's permission has ended. Connect again.")
        if r.status_code not in (200, 202):
            raise Refused(f"Flipkart didn't accept a request from EcomMind.{_reason(r)}")
        return answer(self.name, r)

    @staticmethod
    def _next(url: Optional[str]) -> Optional[str]:
        """The next page's address, only ever at Flipkart: the seller's token is sent to it."""
        if not url:
            return None
        if url.startswith("/") and not url.startswith(("/sellers/", "//")):
            url = "/sellers" + url
        parts = urlsplit(urljoin(API + "/", url))
        if parts.netloc != "api.flipkart.net":
            raise Refused("Flipkart sent an address EcomMind doesn't recognise.")
        return parts._replace(scheme="https").geturl()

    # ------------------------------------------------------------------ listings and stock

    def _search(self, link: Link, page_id: Optional[str]) -> dict:
        return self._call(link, "POST", "/listings/v3/search", json={"filters": {}, "page_id": page_id})

    def _details(self, link: Link, skus: list[str]) -> dict[str, dict]:
        """SKU -> listing, ten at a time."""
        out: dict[str, dict] = {}
        for k in range(0, len(skus), 10):
            out.update(self._call(link, "POST", "/listings/v3/details", json={"sku_ids": skus[k:k + 10]}).get("available") or {})
        return out

    @staticmethod
    def _levels(l: dict) -> Optional[dict[str, int]]:
        """Units at each location the seller sells from. None when Flipkart ships it from its own warehouse."""
        if l.get("fulfillment_profile") == "FBF":
            return None
        return {p["id"]: p.get("inventory") or 0 for p in l.get("locations") or [] if p.get("status") != "DISABLED"} or None

    def pull_products(self, link: Link, page: Optional[str]) -> Page:
        """A search page holds 500 listings, more than one step should read in detail, so it is taken in parts of 100."""
        at = json.loads(page) if page else {"id": None, "from": 0}
        found = self._search(link, at["id"])
        part = found["listings"][at["from"]:at["from"] + 100]
        rows = []
        for sku, l in self._details(link, [x["sku_id"] for x in part]).items():
            if l.get("archived_status") == "ARCHIVED":
                continue
            levels, price = self._levels(l), l.get("price") or {}
            rows.append(Item(l["listing_id"], sku, l.get("product_title") or sku, paise(price.get("flipkart_selling_price") or price.get("selling_price")),
                             sum(levels.values()) if levels else None, "channel" if l.get("fulfillment_profile") == "FBF" else "seller",
                             mrp=paise(price.get("mrp")), data={"productId": l["product_id"], "levels": levels}))
        if at["from"] + 100 < len(found["listings"]):
            nxt = {"id": at["id"], "from": at["from"] + 100}
        else:
            nxt = {"id": found["next_page_id"], "from": 0} if found.get("has_more") else None
        return Page(rows, json.dumps(nxt) if nxt else None)

    def _read(self, link: Link, items: list[Push]) -> dict[str, dict[str, int]]:
        found = self._details(link, [i.sku for i in items])
        return {l["listing_id"]: levels for l in found.values() if (levels := self._levels(l))}

    def read_stock(self, link: Link, items: list[Push]) -> dict[str, int]:
        return {k: sum(v.values()) for k, v in self._read(link, items).items()}

    def push_stock(self, link: Link, items: list[Push]) -> list[Pushed]:
        """Flipkart has no "only if it still says 5", so the quantity is read once more just before it is set. A sale in
        the moment between the two is put right by the next sync."""
        now, body, out = self._read(link, items), {}, {}
        for i in items:
            levels = now.get(i.item_id)
            if levels is None:
                out[i.item_id] = Pushed(i.item_id, False, "Flipkart shows no location of yours for this listing.")
            elif i.expected is not None and sum(levels.values()) != i.expected:
                out[i.item_id] = Pushed(i.item_id, False, "The quantity on Flipkart changed at the same moment. EcomMind will check again.", retry=True)
            else:
                units = self.spread(levels, i.value)
                body[i.sku] = {"product_id": i.data["productId"], "locations": [{"id": k, "inventory": n} for k, n in units.items()]}
        return self._update(link, "/listings/v3/update/inventory", items, body, out)

    def push_price(self, link: Link, items: list[Push]) -> list[Pushed]:
        body, out = {}, {}
        for i in items:
            mrp = i.data.get("mrp")
            if i.value % 100:
                out[i.item_id] = Pushed(i.item_id, False, "Flipkart takes whole rupees only. Set a price without paise.")
            elif not mrp or mrp < i.value:
                out[i.item_id] = Pushed(i.item_id, False, "This price is above the MRP on Flipkart. Change the MRP there first.")
            else:
                body[i.sku] = {"product_id": i.data["productId"], "price": {"mrp": mrp // 100, "selling_price": i.value // 100, "currency": "INR"}}
        return self._update(link, "/listings/v3/update/price", items, body, out)

    def _update(self, link: Link, path: str, items: list[Push], body: dict, out: dict[str, Pushed]) -> list[Pushed]:
        result = self._call(link, "POST", path, json=body) if body else {}
        for i in items:
            if i.item_id in out:
                continue
            r = result.get(i.sku) or {}
            wrong = [*(r.get("errors") or []), *(r.get("attribute_errors") or [])]
            why = next((e.get("description") for e in wrong if e.get("severity") != "WARNING"), "") or "no reason given"
            out[i.item_id] = Pushed(i.item_id, True) if r.get("status") in ("success", "warning") else Pushed(i.item_id, False, f"Flipkart said: {why}"[:280])
        return [out[i.item_id] for i in items]

    # ------------------------------------------------------------------ orders

    @staticmethod
    def _searches(since: datetime, until: datetime) -> list[dict]:
        iso = lambda t: t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")  # noqa: E731
        out = [{"type": "preDispatch", "states": BEFORE, "hold": hold} for hold in (False, True)]
        start = since
        while start < until:
            end = min(start + WINDOW, until)
            out += [{"type": "postDispatch", "states": AFTER, "shipmentTypes": [kind], "orderDate": {"from": iso(start), "to": iso(end)}}
                    for kind in ("NORMAL", "SELF")]
            start = end
        return out + [{"type": "cancelled", "states": ["CANCELLED"], "cancellationType": who, "cancellationDate": {"from": iso(since), "to": iso(until)}}
                      for who in ("marketplaceCancellation", "sellerCancellation", "buyerCancellation")]

    def pull_orders(self, link: Link, since: datetime, page: Optional[str]) -> Page:
        at = json.loads(page) if page else {"n": 0, "url": None, "until": datetime.now(timezone.utc).isoformat()}
        searches = self._searches(since, datetime.fromisoformat(at["until"]))
        if at["url"]:
            d = self._call(link, "GET", self._next(at["url"]))
        else:
            d = self._call(link, "POST", "/v3/shipments/filter/", json={
                "filter": searches[at["n"]], "pagination": {"pageSize": 20}, "sort": {"field": "orderDate", "order": "asc"}})
        ids = {i["orderItemId"] for s in d.get("shipments") or [] for i in s.get("orderItems") or []}
        if d.get("hasMore") and d.get("nextPageUrl"):
            nxt = {**at, "url": d["nextPageUrl"]}
        else:
            nxt = {**at, "n": at["n"] + 1, "url": None} if at["n"] + 1 < len(searches) else None
        return Page(self.pull_known(link, sorted(ids)), json.dumps(nxt) if nxt else None)

    def pull_known(self, link: Link, outside_ids: list[str]) -> list[Order]:
        """Orders as they stand now. A search shows only the shipments in one state, and one order item can be part shipped
        and part cancelled, so each is always read whole."""
        parts: dict[str, list[tuple[dict, dict]]] = {}
        for k in range(0, len(outside_ids), 20):
            ids = outside_ids[k:k + 20]
            for s in self._call(link, "GET", "/v3/shipments", params={"orderItemIds": ",".join(ids)}).get("shipments") or []:
                for i in s.get("orderItems") or []:
                    if i["orderItemId"] in ids:
                        parts.setdefault(i["orderItemId"], []).append((s, i))
        return [self._order(p, self._prices(link, p)) for p in parts.values()]

    def _prices(self, link: Link, parts: list[tuple[dict, dict]]) -> int:
        """What the units that weren't cancelled sold for. Flipkart's documentation doesn't say whether an order item's
        selling price is for one unit or for all of them, so for several units the listing's own price decides."""
        if parts[0][1].get("isReplacement"):
            return 0  # it leaves the shelf like any other unit, but nobody pays for it again
        total = 0
        for _, i in parts:
            price, n = paise((i.get("priceComponents") or {}).get("sellingPrice")) or 0, i["quantity"]
            if i["status"] == "CANCELLED":
                continue
            if n > 1 and price and i.get("sku"):
                known = link.scratch.setdefault("prices", {})
                if i["sku"] not in known:
                    l = self._details(link, [i["sku"]]).get(i["sku"]) or {}
                    known[i["sku"]] = paise((l.get("price") or {}).get("flipkart_selling_price"))
                if (listed := known[i["sku"]]) and abs(price - listed) < abs(price - listed * n):
                    price *= n
            total += price
        return total

    def pull_order(self, link: Link, outside_id: str) -> Optional[Order]:
        return next(iter(self.pull_known(link, [outside_id])), None)

    @staticmethod
    def _order(parts: list[tuple[dict, dict]], amount: int) -> Order:
        """One order item is one order here, under the order number the seller sees."""
        first = parts[0][1]
        sold = [i for _, i in parts if i["status"] != "CANCELLED"]
        total = sum(i["quantity"] for _, i in parts)
        status = "confirmed"
        if not sold:
            status = "cancelled"
        elif all(i["status"] in ARRIVED and not i.get("courierReturn") for i in sold):
            status = "delivered"
        elif all(i["status"] in ARRIVED | SENT for i in sold):
            status = "dispatched"
        placed = when(first["orderDate"]) or datetime.now(timezone.utc)
        return Order(first["orderItemId"], first["orderId"], placed, max((t for s, _ in parts if (t := when(s.get("updatedAt")))), default=placed), status,
                     [Line(first["listingId"], first.get("sku") or "", first.get("title") or first.get("sku") or "", total, amount,
                           cancelled=total - sum(i["quantity"] for i in sold))])

    def pull_returns(self, link: Link, since: datetime, page: Optional[str]) -> Page:
        at = json.loads(page) if page else {"n": 0, "url": None}
        sources = ("customer_return", "courier_return")
        if at["url"]:
            d = self._call(link, "GET", self._next(at["url"]))
        else:
            d = self._call(link, "GET", "/v2/returns", params={"source": sources[at["n"]], "modifiedAfter": since.astimezone(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%S+00:00")})
        rows = [Return(r["orderItemId"], r["listingId"], r.get("quantity") or 1, r.get("quantity") or 1, "rto" if r.get("source") == "courier_return" else "returned",
                       when(r.get("completionDate")) or when(r.get("updatedDate")), line_id=r["returnId"])
                for r in d.get("returnItems") or [] if r.get("status") in ("COMPLETED", "RETURN_COMPLETED")]  # not before it is back with the seller
        if d.get("hasMore", True) and d.get("nextUrl"):
            nxt = {**at, "url": d["nextUrl"]}
        else:
            nxt = {"n": 1, "url": None} if at["n"] == 0 else None
        return Page(rows, json.dumps(nxt) if nxt else None)


def _reason(r: httpx.Response) -> str:
    try:
        e = r.json()["errors"][0]
        return f" It said: {e.get('description') or e.get('message') or e.get('code')}"[:200]
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return ""
