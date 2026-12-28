"""Amazon India, through the Selling Partner API. Checked against developer-docs.amazon.com/sp-api on 28 Dec 2026.

EcomMind is a public application. It asks for no buyer data at all: the order requests leave out the BUYER and
RECIPIENT parts, so no name, phone, address or pincode ever reaches EcomMind, and COD risk can't be scored here.

* An order Amazon ships from its own warehouse (FBA) is recorded but takes nothing from the seller's own stock.
* Amazon allows few reads of the order list (one every three minutes, twenty in a burst), hence ``orders_every``.
* Returns come as a report that Amazon prepares first, so they are read once a day.
"""
from __future__ import annotations

import csv
import io
import json
import zlib
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional
from urllib.parse import quote, urlencode, urlsplit

import httpx

from ...config import settings
from .base import AccessLost, Adapter, Grant, Item, Line, Link, Order, Page, Push, Pushed, Refused, Return, TryLater, answer, call, paise, rupees, soon, when

API = "https://sellingpartnerapi-eu.amazon.com"  # India is served from the EU endpoint
INDIA = "A21TJRUUN4KGV"
CONSENT = "https://sellercentral.amazon.in/apps/authorize/consent"
TOKEN = "https://api.amazon.com/auth/o2/token"
SETTLEMENT = "GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2"
RETURNS = "GET_FLAT_FILE_RETURNS_DATA_BY_RETURN_DATE"
MAX_REPORT = 40 * 1024 * 1024


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Amazon(Adapter):
    id, name, guards_stock = "amazon", "Amazon", True
    gives_place = False
    orders_every = timedelta(minutes=3)
    steps = ("warehouse", "settlements", "fees", "returns_report")

    # ------------------------------------------------------------------ access

    def configured(self) -> bool:
        return bool(settings.amazon_app_id and settings.amazon_client_id and settings.amazon_client_secret)

    def authorise_url(self, shop: str, state: str, back_to: str, want_price: bool) -> str:
        draft = {"version": "beta"} if settings.amazon_app_draft else {}
        return f"{CONSENT}?" + urlencode({"application_id": settings.amazon_app_id, "state": state, "redirect_uri": back_to, **draft})

    def finish(self, params: Mapping[str, str], raw_query: str, shop: str, back_to: str) -> Grant:
        code, seller = params.get("spapi_oauth_code"), (params.get("selling_partner_id") or "").strip()
        if not code or not seller:
            raise Refused("Amazon didn't send its approval. Start again.")
        g = self._token({"grant_type": "authorization_code", "code": code, "redirect_uri": back_to})
        g.shop_id, g.shop_name = seller, f"Seller {seller}"
        g.refresh_expires_at = soon(365 * 24 * 3600)  # Amazon asks sellers to approve again every year
        # The seller id came through the browser, so make sure this token really belongs to that account.
        self._call(Link(seller, g.access_token, {}), "GET", f"/listings/2021-08-01/items/{quote(seller, safe='')}", params={
            "marketplaceIds": INDIA, "pageSize": 1})
        return g

    def refresh(self, shop: str, refresh_token: str) -> Grant:
        g = self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})
        if g.refresh_token == refresh_token:
            g.refresh_token = None  # unchanged, and so is the day the approval ends
        return g

    def _token(self, form: dict) -> Grant:
        r = call(self.name, "POST", TOKEN, data={**form, "client_id": settings.amazon_client_id, "client_secret": settings.amazon_client_secret})
        d = answer(self.name, r)
        if r.status_code != 200:
            if d.get("error") in ("invalid_client", "unauthorized_client"):  # EcomMind's own keys, which the seller can't fix
                raise TryLater("Amazon didn't accept EcomMind's own app keys. This is for EcomMind to fix.", 3600)
            raise AccessLost("Amazon's permission has ended. Connect again.")
        return Grant(d["access_token"], d.get("refresh_token"), soon(d.get("expires_in")))

    # ------------------------------------------------------------------ one call

    def _call(self, link: Link, method: str, path: str, **kw: Any) -> Any:
        r = call(self.name, method, API + path, link=link, headers={"x-amz-access-token": link.token}, **kw)
        if r.status_code in (401, 403):
            if r.status_code == 401 or "revoked" in r.text.lower() or "expired" in r.text.lower():
                raise AccessLost("Amazon's permission has ended. Connect again.")
            raise Refused("Amazon didn't allow EcomMind to read or change this. The account may lack that permission.")
        if r.status_code not in (200, 202, 207):
            raise Refused(f"Amazon didn't accept a request from EcomMind.{_reason(r)}")
        return answer(self.name, r)

    # ------------------------------------------------------------------ listings and stock

    def _items(self, link: Link, **params: Any) -> dict:
        return self._call(link, "GET", f"/listings/2021-08-01/items/{quote(link.shop_id, safe='')}", params={
            "marketplaceIds": INDIA, "includedData": "summaries,offers,fulfillmentAvailability", "pageSize": 20, **params})

    @staticmethod
    def _own(l: dict) -> Optional[int]:
        """Units the seller ships. None when the listing has no such count, or Amazon ships it."""
        mine = [f for f in l.get("fulfillmentAvailability") or [] if f.get("fulfillmentChannelCode") == "DEFAULT"]
        return (mine[0].get("quantity") or 0) if mine else None

    def pull_products(self, link: Link, page: Optional[str]) -> Page:
        """One search ends after 1,000 listings, so the next one starts at the last creation date seen."""
        at = json.loads(page) if page else {"after": None, "token": None, "seen": 0}
        params = {"sortBy": "createdDate", "sortOrder": "ASC", **({"createdAfter": at["after"]} if at["after"] else {}),
                  **({"pageToken": at["token"]} if at["token"] else {})}
        d = self._items(link, **params)
        rows, last = [], None
        for l in d.get("items") or []:
            s = next((x for x in l.get("summaries") or [] if x["marketplaceId"] == INDIA), {})
            last = s.get("createdDate") or last
            offer = next((o for o in l.get("offers") or [] if o.get("offerType") == "B2C" and o["marketplaceId"] == INDIA), {})
            own, codes = self._own(l), [f.get("fulfillmentChannelCode") for f in l.get("fulfillmentAvailability") or []]
            rows.append(Item(l["sku"], l["sku"], s.get("itemName") or l["sku"], paise((offer.get("price") or {}).get("amount")), own,
                             "channel" if codes and own is None else "seller", data={"asin": s.get("asin")}))
        token, seen = (d.get("pagination") or {}).get("nextToken"), at["seen"] + len(rows)
        if token:
            nxt = {**at, "token": token, "seen": seen}
        elif seen >= 1000 and last and last != at["after"]:
            nxt = {"after": last, "token": None, "seen": 0}
        else:
            nxt = None
        return Page(rows, json.dumps(nxt) if nxt else None)

    def read_stock(self, link: Link, items: list[Push]) -> dict[str, int]:
        found: list[dict] = []
        plain = [i.sku for i in items if "," not in i.sku]
        for k in range(0, len(plain), 20):
            found += self._items(link, identifiers=",".join(plain[k:k + 20]), identifiersType="SKU").get("items") or []
        for i in items:
            if "," in i.sku:  # a comma would split it in two in a list
                found.append(self._call(link, "GET", f"/listings/2021-08-01/items/{quote(link.shop_id, safe='')}/{quote(i.sku, safe='')}", params={
                    "marketplaceIds": INDIA, "includedData": "fulfillmentAvailability"}))
        return {l["sku"]: n for l in found if (n := self._own(l)) is not None}

    def push_stock(self, link: Link, items: list[Push]) -> list[Pushed]:
        """Amazon has no "only if it still says 5", so the quantity is read once more just before it is set."""
        now, out = self.read_stock(link, items), []
        for i in items:
            if i.item_id not in now:
                out.append(Pushed(i.item_id, False, "Amazon shows no stock of yours for this listing."))
            elif i.expected is not None and now[i.item_id] != i.expected:
                out.append(Pushed(i.item_id, False, "The quantity on Amazon changed at the same moment. EcomMind will check again.", retry=True))
            else:
                out.append(self._patch(link, i, "fulfillment_availability", {"fulfillment_channel_code": "DEFAULT", "quantity": i.value}))
        return out

    def push_price(self, link: Link, items: list[Push]) -> list[Pushed]:
        return [self._patch(link, i, "purchasable_offer", {
            "currency": "INR", "audience": "ALL", "marketplace_id": INDIA,
            "our_price": [{"schedule": [{"value_with_tax": float(rupees(i.value))}]}]}) for i in items]  # a JSON number, as Amazon asks

    def _patch(self, link: Link, i: Push, attribute: str, value: dict) -> Pushed:
        d = self._call(link, "PATCH", f"/listings/2021-08-01/items/{quote(link.shop_id, safe='')}/{quote(i.sku, safe='')}", params={"marketplaceIds": INDIA},
                       json={"productType": "PRODUCT", "patches": [{"op": "merge", "path": f"/attributes/{attribute}", "value": [value]}]})
        if d.get("status") == "ACCEPTED":
            return Pushed(i.item_id, True)
        why = next((x.get("message") for x in d.get("issues") or [] if x.get("severity") == "ERROR"), None) or "no reason given"
        return Pushed(i.item_id, False, f"Amazon said: {why}"[:280])

    # ------------------------------------------------------------------ orders

    def pull_orders(self, link: Link, since: datetime, page: Optional[str]) -> Page:
        d = self._call(link, "GET", "/orders/2026-01-01/orders", params={
            "lastUpdatedAfter": _iso(since), "marketplaceIds": INDIA, "maxResultsPerPage": 100,
            "includedData": "PROCEEDS,CANCELLATION,FULFILLMENT,PAYMENT,PACKAGES", **({"paginationToken": page} if page else {})})
        rows = [self._order(o) for o in d.get("orders") or [] if o["salesChannel"].get("channelName") != "NON_AMAZON"
                and o["salesChannel"].get("marketplaceId") in (None, INDIA)]  # Amazon also ships orders from other sites: not its sales
        return Page(rows, (d.get("pagination") or {}).get("nextToken"))

    def pull_order(self, link: Link, outside_id: str) -> Optional[Order]:
        d = self._call(link, "GET", f"/orders/2026-01-01/orders/{quote(outside_id, safe='')}", params={
            "includedData": "PROCEEDS,CANCELLATION,FULFILLMENT,PAYMENT,PACKAGES"})
        return self._order(d["order"]) if d.get("order") else None

    @staticmethod
    def _order(o: dict) -> Order:
        f = o.get("fulfillment") or {}
        state = f.get("fulfillmentStatus") or "PENDING"
        packages = [p for p in o.get("packages") or [] if (p.get("packageStatus") or {}).get("status") != "CANCELLED"]
        if state in ("CANCELLED", "UNFULFILLABLE"):
            status = "cancelled"
        elif state == "SHIPPED":
            status = "delivered" if packages and all((p.get("packageStatus") or {}).get("status") == "DELIVERED" for p in packages) else "dispatched"
        else:  # a pending order is already set aside by Amazon, so it is set aside here too
            status = "confirmed"
        free = any("ORIGINAL_ID" in (a.get("associationType") or "") and a["associationType"].startswith("REPLACEMENT") for a in o.get("associatedOrders") or [])
        paid = [p.get("paymentMethod") for p in (o.get("payment") or {}).get("paymentExecutions") or [] if p.get("paymentMethod")]
        lines = []
        for i in o["orderItems"]:
            p, n, live = i["product"], i["quantityOrdered"], i.get("fulfillment") or {}
            left = n
            if status == "cancelled":
                left = 0
            elif state in ("UNSHIPPED", "PARTIALLY_SHIPPED", "SHIPPED") and live.get("quantityFulfilled") is not None and live.get("quantityUnfulfilled") is not None:
                left = min(n, live["quantityFulfilled"] + live["quantityUnfulfilled"])
            elif (i.get("cancellation") or {}).get("cancellationExecution"):
                left = 0
            sku = p.get("sellerSku") or p.get("asin") or ""
            lines.append(Line(sku, sku, p.get("title") or sku, n, 0 if free or not left else _paid(i, left), cancelled=n - left))
        return Order(o["orderId"], o["orderId"], when(o["createdTime"]) or datetime.now(timezone.utc),
                     when(o["lastUpdatedTime"]) or datetime.now(timezone.utc), status, lines,
                     payment=("cod" if any("cashondelivery" in m.lower().replace("_", "") or m.upper() == "COD" for m in paid) else "prepaid") if paid else None,
                     fulfilled_by="channel" if f.get("fulfilledBy") == "AMAZON" else "seller")

    # ------------------------------------------------------------------ reports

    def pull_returns(self, link: Link, since: datetime, page: Optional[str]) -> Page:
        """``page`` is the id of the report asked for earlier."""
        if not page:
            began = max(since, datetime.now(timezone.utc) - timedelta(days=59))  # one report covers 60 days at most
            d = self._call(link, "POST", "/reports/2021-06-30/reports", json={
                "reportType": RETURNS, "marketplaceIds": [INDIA], "dataStartTime": _iso(began), "dataEndTime": _iso(datetime.now(timezone.utc))})
            return Page([], d["reportId"], wait=60)
        d = self._call(link, "GET", f"/reports/2021-06-30/reports/{quote(page, safe='')}")
        if d["processingStatus"] in ("IN_QUEUE", "IN_PROGRESS"):
            return Page([], page, wait=120)
        if d["processingStatus"] != "DONE" or not d.get("reportDocumentId"):
            return Page([])  # Amazon cancels a report that has nothing in it
        text = self._document(link, d["reportDocumentId"]).decode("utf-8-sig", errors="replace")
        rows = []
        for r in csv.DictReader(io.StringIO(text), delimiter="\t"):
            r = {(k or "").strip().lower().replace("-", " ").replace("_", " "): (v or "").strip() for k, v in r.items() if isinstance(v, str)}
            back, units = _day(r.get("return delivery date")), r.get("return quantity") or "1"
            if not back or not units.isdigit() or not r.get("order id"):
                continue  # not before it is back with the seller
            rma = r.get("amazon rma id") or r.get("merchant rma id") or r.get("order item id") or ""
            rows.append(Return(r["order id"], r.get("merchant sku", ""), int(units), int(units), "returned", back,
                               refunded=paise(r.get("refunded amount", "").replace(",", "")) or 0, line_id=f"{rma}:{r.get('merchant sku', '')}"))
        return Page(rows)

    def _document(self, link: Link, document_id: str) -> bytes:
        d = self._call(link, "GET", f"/reports/2021-06-30/documents/{quote(document_id, safe='')}")
        if urlsplit(d["url"]).scheme != "https":
            raise Refused("Amazon sent a report address EcomMind doesn't trust.")
        r = call(self.name, "GET", d["url"], link=link)  # already signed by Amazon: the seller's token is not sent along
        if r.status_code != 200:
            raise TryLater("Amazon's report couldn't be downloaded. EcomMind will try again.", 300)
        body = r.content
        if d.get("compressionAlgorithm") == "GZIP":
            z = zlib.decompressobj(31)
            try:
                body = z.decompress(body, MAX_REPORT)
            except zlib.error:
                raise TryLater("Amazon's report couldn't be opened. EcomMind will try again.", 300) from None
            if z.unconsumed_tail:
                raise Refused("A report from Amazon is too large for EcomMind to read.")
        return body

    def settlement_reports(self, link: Link) -> list[str]:
        """Amazon makes these by itself after each settlement; they can't be asked for."""
        out, params = [], {"reportTypes": SETTLEMENT, "processingStatuses": "DONE", "pageSize": 100,
                           "createdSince": _iso(datetime.now(timezone.utc) - timedelta(days=89))}
        while params:
            d = self._call(link, "GET", "/reports/2021-06-30/reports", params=params)
            out += [r for r in d.get("reports") or [] if r.get("reportDocumentId")]
            params = {"nextToken": d["nextToken"]} if d.get("nextToken") else None
        link.scratch["documents"] = {r["reportId"]: r["reportDocumentId"] for r in out}
        return [r["reportId"] for r in sorted(out, key=lambda r: r["createdTime"])]

    def settlement_report(self, link: Link, ref: str) -> bytes:
        return self._document(link, link.scratch["documents"][ref])

    # ------------------------------------------------------------------ Amazon's warehouse and fees

    def pull_warehouse(self, link: Link, page: Optional[str]) -> Page:
        """Read in one go: Amazon's marker for the next page only works for 30 seconds."""
        rows, token = [], None
        while True:
            if link.left() < 6:
                raise TryLater("Amazon's warehouse list is long. EcomMind carries on shortly.", 60)
            d = self._call(link, "GET", "/fba/inventory/v1/summaries", params={
                "details": "true", "granularityType": "Marketplace", "granularityId": INDIA, "marketplaceIds": INDIA, **({"nextToken": token} if token else {})})
            rows += [(s["sellerSku"], (s.get("inventoryDetails") or {}).get("fulfillableQuantity") or 0)
                     for s in (d.get("payload") or {}).get("inventorySummaries") or [] if s.get("sellerSku")]
            token = (d.get("pagination") or {}).get("nextToken")
            if not token:
                return Page(rows)

    def fee_estimates(self, link: Link, items: list[Push]) -> dict[str, float]:
        d = self._call(link, "POST", "/products/fees/v0/feesEstimate", json=[{
            "FeesEstimateRequest": {"MarketplaceId": INDIA, "IsAmazonFulfilled": i.data.get("fulfilledBy") == "channel", "Identifier": str(n),
                                    "PriceToEstimateFees": {"ListingPrice": {"CurrencyCode": "INR", "Amount": float(rupees(i.value))}}},
            "IdType": "SellerSKU", "IdValue": i.sku} for n, i in enumerate(items)])
        out = {}
        for r in d if isinstance(d, list) else []:
            n = (r.get("FeesEstimateIdentifier") or {}).get("SellerInputIdentifier") or ""
            fee = next((paise(x["FinalFee"].get("Amount")) for x in (r.get("FeesEstimate") or {}).get("FeeDetailList") or []
                        if x.get("FeeType") == "ReferralFee"), None)
            if r.get("Status") == "Success" and fee is not None and n.isdigit() and int(n) < len(items):
                i = items[int(n)]
                out[i.item_id] = round(fee / i.value * 100, 2)
        return out


def _paid(i: dict, units: int) -> int:
    """What the customer pays for the goods, GST included, after discounts and without delivery charges."""
    total = {"ITEM": 0, "TAX": 0, "DISCOUNT": 0}
    found = False
    for b in (i.get("proceeds") or {}).get("breakdowns") or []:
        if b["type"] not in total:
            continue
        found = True
        parts = {x.get("subtype"): paise((x.get("value") or {}).get("amount")) or 0 for x in b.get("detailedBreakdowns") or []}
        whole = paise((b.get("subtotal") or {}).get("amount")) or 0
        if b["type"] == "TAX" and parts:
            total["TAX"] += parts.get("ITEM", 0) - parts.get("DISCOUNT", 0)
        else:
            total[b["type"]] += parts.get("ITEM", 0) if b["type"] == "DISCOUNT" and parts else whole
    if found:
        return max(0, total["ITEM"] + total["TAX"] - abs(total["DISCOUNT"]))
    return (paise((((i["product"].get("price") or {}).get("unitPrice")) or {}).get("amount")) or 0) * units  # not priced yet while pending


def _day(text: Optional[str]) -> Optional[datetime]:
    if not text:
        return None
    for f in ("%d-%b-%Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(text[:11].strip(), f).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return when(text)


def _reason(r: httpx.Response) -> str:
    try:
        return f" It said: {r.json()['errors'][0]['message']}"[:200]
    except (ValueError, KeyError, IndexError, TypeError):
        return ""
