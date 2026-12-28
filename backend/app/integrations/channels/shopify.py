"""Shopify, through the GraphQL Admin API. Checked against shopify.dev on 28 Dec 2026, API version 2026-10.

Scopes: read_products (listings), write_inventory (read and set stock, and see the locations it is at), read_orders
(orders of the last 60 days with their refunds, and events about them). write_products is asked for only when the
seller wants EcomMind to update prices.

A customer's phone number is read only for a cash order that must be confirmed on WhatsApp, and only after Shopify has
approved EcomMind for phone numbers (WHATSAPP_SHOPIFY_PHONES).

A query costs one point per object it could return and may cost at most 1,000, which is what sets the page sizes here.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
import uuid
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Mapping, Optional
from urllib.parse import parse_qsl, urlencode

from ...config import settings
from .base import (
    AccessLost, Adapter, ChannelError, Contact, Event, Grant, Item, Line, Link, Order, Page, Push, Pushed, Refused, TryLater, answer, call, paise, rupees, soon,
    when,
)

VERSION = "2026-10"
SHOP = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9\-]*\.myshopify\.com")
SCOPES = ("read_products", "write_inventory", "read_orders")
TOPICS = {  # what each event needs to say; nothing about the customer is asked for
    "ORDERS_CREATE": ["id"], "ORDERS_UPDATED": ["id"], "ORDERS_CANCELLED": ["id"], "REFUNDS_CREATE": ["id", "order_id"],
    "INVENTORY_LEVELS_UPDATE": ["inventory_item_id", "location_id", "available"], "APP_UNINSTALLED": ["id"],
}
COD = re.compile(r"cash on delivery|\bcod\b", re.I)

LEVELS = """inventoryItem { id tracked inventoryLevels(first: 10) { nodes {
    location { id isActive fulfillsOnlineOrders isFulfillmentService } quantities(names: ["available"]) { quantity } } } }"""
PRODUCTS = """query($after: String) { productVariants(first: 25, after: $after) { pageInfo { hasNextPage endCursor }
  nodes { id sku displayName price compareAtPrice product { id } %s } } }""" % LEVELS
STOCK = "query($ids: [ID!]!) { nodes(ids: $ids) { ... on ProductVariant { id %s } } }" % LEVELS

LINE = """id sku name quantity currentQuantity variant { id }
  discountedUnitPriceAfterAllDiscountsSet { shopMoney { amount } } taxLines(first: 3) { rate }"""
ORDER = """id name createdAt updatedAt cancelledAt taxesIncluded displayFinancialStatus displayFulfillmentStatus paymentGatewayNames
  shippingAddress { city province zip } fulfillments(first: 5) { displayStatus } refunds(first: 1) { id }"""
ORDERS = """query($after: String, $query: String!) { orders(first: 10, after: $after, query: $query, sortKey: UPDATED_AT) {
  pageInfo { hasNextPage endCursor } nodes { %s lineItems(first: 10) { pageInfo { hasNextPage } nodes { %s } } } } }""" % (ORDER, LINE)
ONE_ORDER = """query($id: ID!, $after: String) { order(id: $id) { %s lineItems(first: 50, after: $after) {
  pageInfo { hasNextPage endCursor } nodes { %s } } } }""" % (ORDER, LINE)
CONTACT = """query($id: ID!) { order(id: $id) { phone shippingAddress { phone } customAttributes { key value }
  totalOutstandingSet { shopMoney { amount } } lineItems(first: 20) { nodes { name currentQuantity } } } }"""
AGREED = "whatsapp order updates"  # the box a shop adds to its cart page saves its answer on the order under this name
REFUND_LINE = "quantity restockType lineItem { id } subtotalSet { shopMoney { amount } } totalTaxSet { shopMoney { amount } }"
REFUNDS = """query($id: ID!) { order(id: $id) { refunds(first: 20) { id refundLineItems(first: 5) {
  pageInfo { hasNextPage } nodes { %s } } } } }""" % REFUND_LINE
ONE_REFUND = """query($id: ID!, $after: String) { refund(id: $id) { refundLineItems(first: 100, after: $after) {
  pageInfo { hasNextPage endCursor } nodes { %s } } } }""" % REFUND_LINE

SET_STOCK = """mutation($input: InventorySetQuantitiesInput!, $key: String!) { inventorySetQuantities(input: $input) @idempotent(key: $key) {
  userErrors { code field message } } }"""
SET_PRICE = """mutation($product: ID!, $variants: [ProductVariantsBulkInput!]!) {
  productVariantsBulkUpdate(productId: $product, variants: $variants, allowPartialUpdates: true) { userErrors { field message } } }"""
SUBSCRIBE = """mutation($topic: WebhookSubscriptionTopic!, $sub: WebhookSubscriptionInput!) {
  webhookSubscriptionCreate(topic: $topic, webhookSubscription: $sub) { userErrors { message } } }"""


def _number(gid: str) -> str:
    return gid.rsplit("/", 1)[-1].split("?")[0]


def _signature(message: bytes) -> bytes:
    return hmac.new(settings.shopify_client_secret.encode(), message, hashlib.sha256).digest()


class Shopify(Adapter):
    id, name, needs_shop, guards_stock, push_batch = "shopify", "Shopify", True, True, 50

    # ------------------------------------------------------------------ access

    def configured(self) -> bool:
        return bool(settings.shopify_client_id and settings.shopify_client_secret)

    def clean_shop(self, shop: str) -> str:
        """Accepts "my-shop", its myshopify.com address, or the address of its admin. Anything else is refused, because
        this name decides which server receives EcomMind's secret."""
        text = re.sub(r"^https?://", "", shop.strip().lower())
        if m := re.match(r"admin\.shopify\.com/store/([a-z0-9][a-z0-9\-]*)", text):
            text = m[1]
        text = text.split("/")[0]
        if "." not in text:
            text += ".myshopify.com"
        if not SHOP.fullmatch(text):
            raise ChannelError("Enter your store's Shopify address, like my-shop.myshopify.com. It's under Settings, then Domains, in Shopify.")
        return text

    def authorise_url(self, shop: str, state: str, back_to: str, want_price: bool) -> str:
        scopes = ("write_products", *SCOPES) if want_price else SCOPES
        return f"https://{shop}/admin/oauth/authorize?" + urlencode({
            "client_id": settings.shopify_client_id, "scope": ",".join(scopes), "redirect_uri": back_to, "state": state})

    def finish(self, params: Mapping[str, str], raw_query: str, shop: str, back_to: str) -> Grant:
        pairs = parse_qsl(raw_query, keep_blank_values=True)
        message = "&".join(f"{k}={v}" for k, v in sorted(p for p in pairs if p[0] != "hmac"))
        if not hmac.compare_digest(_signature(message.encode()).hex().encode(), params.get("hmac", "").encode()):
            raise Refused("Shopify's answer couldn't be verified. Start again.")
        if params.get("shop", "") != shop or not SHOP.fullmatch(shop):
            raise Refused("That answer was for a different store. Start again.")
        g = self._token(shop, {"code": params.get("code", ""), "expiring": "1"})
        have = set(g.scopes.split(","))
        if not all(s in have or s.replace("read_", "write_") in have for s in SCOPES):
            raise Refused("Shopify didn't give EcomMind all the access it asked for. Start again.")
        s = self._gql(Link(shop, g.access_token, {}), "{ shop { name myshopifyDomain currencyCode taxesIncluded } }", {})["shop"]
        if s["currencyCode"] != "INR":
            raise Refused("EcomMind works in rupees, and this store sells in another currency.")
        g.shop_id, g.shop_name, g.details = s["myshopifyDomain"], s["name"], {"taxesIncluded": s["taxesIncluded"]}
        return g

    def refresh(self, shop: str, refresh_token: str) -> Grant:
        return self._token(shop, {"grant_type": "refresh_token", "refresh_token": refresh_token})

    def _token(self, shop: str, form: dict) -> Grant:
        r = call(self.name, "POST", f"https://{shop}/admin/oauth/access_token", headers={"Accept": "application/json"},
                 data={"client_id": settings.shopify_client_id, "client_secret": settings.shopify_client_secret, **form})
        if r.status_code != 200:
            raise AccessLost("Shopify's permission has ended. Connect again.")
        d = answer(self.name, r)
        return Grant(d["access_token"], d.get("refresh_token"), soon(d.get("expires_in")), soon(d.get("refresh_token_expires_in")), d.get("scope") or "")

    def can_push_price(self, scopes: str) -> bool:
        return "write_products" in scopes.split(",")

    def after_connect(self, link: Link, events_url: str) -> None:
        for topic, fields in TOPICS.items():  # one that is there already answers with an error, which is fine
            self._gql(link, SUBSCRIBE, {"topic": topic, "sub": {"uri": events_url, "includeFields": fields}})

    def disconnect(self, link: Link) -> None:
        self._gql(link, "mutation { appUninstall { userErrors { message } } }", {})

    # ------------------------------------------------------------------ one GraphQL call

    def _gql(self, link: Link, query: str, variables: dict) -> dict:
        for _ in range(4):
            r = call(self.name, "POST", f"https://{link.shop_id}/admin/api/{VERSION}/graphql.json", link=link,
                     headers={"X-Shopify-Access-Token": link.token}, json={"query": query, "variables": variables})
            if r.status_code == 401:
                raise AccessLost("Shopify's permission has ended. Connect again.")
            if r.status_code in (402, 404, 423):
                raise TryLater("This Shopify store is paused or closed, so it can't be read right now.", 3600)
            if r.status_code != 200:
                raise Refused("Shopify didn't allow this. Connect again if it keeps happening.")
            d = answer(self.name, r)
            errors, cost = d.get("errors") or [], (d.get("extensions") or {}).get("cost") or {}
            errors = errors if isinstance(errors, list) else [{}]
            throttle = cost.get("throttleStatus") or {}
            rate = throttle.get("restoreRate") or 100
            if any((e.get("extensions") or {}).get("code") == "THROTTLED" for e in errors):
                wait = max(1.0, ((cost.get("requestedQueryCost") or 1000) - (throttle.get("currentlyAvailable") or 0)) / rate)
                if link.left() < wait + 8:
                    break
                time.sleep(wait)
                continue
            data = d.get("data") or {}
            if errors and (not data or any(v is None for v in data.values())):
                denied = any((e.get("extensions") or {}).get("code") == "ACCESS_DENIED" for e in errors)
                raise Refused("Shopify hasn't approved EcomMind to read this yet." if denied else "Shopify didn't understand a request from EcomMind.")
            return data  # a single field left out, such as an address EcomMind isn't approved for, is no reason to stop
        raise TryLater("Shopify asked EcomMind to slow down. It carries on shortly.", 60)

    # ------------------------------------------------------------------ products and stock

    @staticmethod
    def _levels(node: dict) -> Optional[dict[str, int]]:
        """Units ready to sell at each of the store's own locations, or None when Shopify isn't counting them."""
        item = node.get("inventoryItem") or {}
        if not item.get("tracked"):
            return None
        out = {}
        for l in item["inventoryLevels"]["nodes"]:
            place = l["location"]
            if place["isActive"] and place["fulfillsOnlineOrders"] and not place["isFulfillmentService"]:
                out[_number(place["id"])] = sum(q["quantity"] for q in l["quantities"])
        return out or None

    def pull_products(self, link: Link, page: Optional[str]) -> Page:
        d = self._gql(link, PRODUCTS, {"after": page})["productVariants"]
        with_gst = link.details.get("taxesIncluded", True)
        rows = []
        for v in d["nodes"]:
            levels = self._levels(v)
            rows.append(Item(_number(v["id"]), v["sku"] or "", v["displayName"], paise(v["price"]) if with_gst else None,
                             sum(levels.values()) if levels else None, mrp=paise(v["compareAtPrice"]) if with_gst else None,
                             data={"productId": v["product"]["id"], "stockRef": _number(v["inventoryItem"]["id"]), "levels": levels}))
        return Page(rows, d["pageInfo"]["endCursor"] if d["pageInfo"]["hasNextPage"] else None)

    def read_stock(self, link: Link, items: list[Push]) -> dict[str, int]:
        out = {}
        for k in range(0, len(items), 25):
            ids = [f"gid://shopify/ProductVariant/{i.item_id}" for i in items[k:k + 25]]
            for v in self._gql(link, STOCK, {"ids": ids})["nodes"]:
                levels = self._levels(v) if v else None
                if levels:
                    out[_number(v["id"])] = sum(levels.values())
                    link.scratch.setdefault("levels", {})[_number(v["id"])] = levels
        return out

    def push_stock(self, link: Link, items: list[Push]) -> list[Pushed]:
        failed: dict[str, Pushed] = {}
        for _ in range(3):  # Shopify applies all of a request or none, so what it objects to is left out and the rest sent again
            quantities, owner = [], []
            for i in items:
                if i.item_id in failed:
                    continue
                levels = link.scratch["levels"][i.item_id]
                for place, units in self.spread(levels, i.value).items():
                    if units == levels[place]:
                        continue
                    quantities.append({"inventoryItemId": f"gid://shopify/InventoryItem/{i.data['stockRef']}", "locationId": f"gid://shopify/Location/{place}",
                                       "quantity": units, "changeFromQuantity": levels[place]})
                    owner.append(i.item_id)
            if not quantities:
                break
            key = str(uuid.uuid4())
            errors = self._gql(link, SET_STOCK, {"key": key, "input": {
                "name": "available", "reason": "correction", "referenceDocumentUri": f"ecommind://sync/{key}", "quantities": quantities}},
            )["inventorySetQuantities"]["userErrors"]
            if not errors:
                return [failed.get(i.item_id) or Pushed(i.item_id, True) for i in items]
            before = len(failed)
            for e in errors:
                stale = e.get("code") in ("CHANGE_FROM_QUANTITY_STALE", "COMPARE_QUANTITY_STALE")
                n = next((int(x) for x in e.get("field") or [] if str(x).isdigit()), None)
                for item_id in [owner[n]] if n is not None and n < len(owner) else []:
                    failed[item_id] = Pushed(item_id, False, "The quantity in Shopify changed at the same moment. EcomMind will check again." if stale
                                             else f"Shopify said: {e.get('message', '')}"[:280], retry=stale)
            if len(failed) == before:
                break  # it didn't say which one, so none of them went through
        return [failed.get(i.item_id) or Pushed(i.item_id, False, "Shopify didn't accept this stock update.", retry=True) for i in items]

    def push_price(self, link: Link, items: list[Push]) -> list[Pushed]:
        if not link.details.get("taxesIncluded", True):
            why = "Prices in this Shopify store don't include GST and EcomMind's do, so EcomMind doesn't update them."
            return [Pushed(i.item_id, False, why) for i in items]
        products: dict[str, list[Push]] = {}
        for i in items:
            products.setdefault(i.data["productId"], []).append(i)
        out = []
        for product, group in products.items():
            errors = self._gql(link, SET_PRICE, {"product": product, "variants": [
                {"id": f"gid://shopify/ProductVariant/{i.item_id}", "price": rupees(i.value)} for i in group]})["productVariantsBulkUpdate"]["userErrors"]
            bad = {}
            for e in errors:
                n = next((int(x) for x in e.get("field") or [] if str(x).isdigit()), None)
                for i in [group[n]] if n is not None and n < len(group) else group:
                    bad[i.item_id] = f"Shopify said: {e.get('message', '')}"[:280]
            out += [Pushed(i.item_id, i.item_id not in bad, bad.get(i.item_id, "")) for i in group]
        return out

    # ------------------------------------------------------------------ orders

    def pull_orders(self, link: Link, since: datetime, page: Optional[str]) -> Page:
        after = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        d = self._gql(link, ORDERS, {"after": page, "query": f"updated_at:>='{after}'"})["orders"]
        rows = [self._order(link, o) if not o["lineItems"]["pageInfo"]["hasNextPage"] else self.pull_order(link, _number(o["id"])) for o in d["nodes"]]
        return Page([o for o in rows if o and o.lines], d["pageInfo"]["endCursor"] if d["pageInfo"]["hasNextPage"] else None)

    def pull_order(self, link: Link, outside_id: str) -> Optional[Order]:
        gid, after, order = f"gid://shopify/Order/{outside_id}", None, None
        while True:
            o = self._gql(link, ONE_ORDER, {"id": gid, "after": after})["order"]
            if o is None:
                return None
            if order is None:
                order = o
            else:
                order["lineItems"]["nodes"] += o["lineItems"]["nodes"]
            if not o["lineItems"]["pageInfo"]["hasNextPage"]:
                return self._order(link, order)
            after = o["lineItems"]["pageInfo"]["endCursor"]

    def pull_contact(self, link: Link, outside_id: str) -> Optional[Contact]:
        o = self._gql(link, CONTACT, {"id": f"gid://shopify/Order/{outside_id}"}).get("order")
        if not o:
            return None
        notes = {str(a.get("key")).strip().lower(): str(a.get("value")).strip().lower() for a in o.get("customAttributes") or []}
        lines = [l for l in (o.get("lineItems") or {}).get("nodes") or [] if l["currentQuantity"]]
        item = f"{lines[0]['currentQuantity']} × {lines[0]['name']}" if lines else ""
        if len(lines) > 1:
            item = f"{item[:120]} + {len(lines) - 1}"
        return Contact(o.get("phone") or (o.get("shippingAddress") or {}).get("phone"), notes.get(AGREED) in ("yes", "true", "1", "on"), item,
                       paise(((o.get("totalOutstandingSet") or {}).get("shopMoney") or {}).get("amount")))

    def _refunds(self, link: Link, gid: str) -> list[dict]:
        lines = []
        for r in (self._gql(link, REFUNDS, {"id": gid})["order"] or {}).get("refunds") or []:
            part = r["refundLineItems"]
            if not part["pageInfo"]["hasNextPage"]:
                lines += part["nodes"]
                continue
            after = None
            while True:
                part = self._gql(link, ONE_REFUND, {"id": r["id"], "after": after})["refund"]["refundLineItems"]
                lines += part["nodes"]
                if not part["pageInfo"]["hasNextPage"]:
                    break
                after = part["pageInfo"]["endCursor"]
        return lines

    def _order(self, link: Link, o: dict) -> Order:
        """Shopify removes units from an order in four ways. Cancelled before shipping (or edited out): never sold.
        Returned and restocked: back on the shelf. Refunded without restocking: gone. An order cancelled as a whole
        puts everything back except what was marked as not restocked."""
        cancelled_all = bool(o["cancelledAt"])
        back: dict[str, dict[str, int]] = {}
        for r in self._refunds(link, o["id"]) if o["refunds"] else []:
            b = back.setdefault(r["lineItem"]["id"], {"cancelled": 0, "returned": 0, "restocked": 0, "money": 0, "lost": 0})
            n, how = r["quantity"], r["restockType"]
            if cancelled_all:
                b["lost"] += n if how == "NO_RESTOCK" else 0
            elif how == "CANCEL":
                b["cancelled"] += n
            else:
                b["returned"] += n
                b["restocked"] += 0 if how == "NO_RESTOCK" else n
            if how != "CANCEL":
                b["money"] += paise(r["subtotalSet"]["shopMoney"]["amount"]) or 0
                b["money"] += 0 if o["taxesIncluded"] else paise(r["totalTaxSet"]["shopMoney"]["amount"]) or 0
        lines = []
        for l in o["lineItems"]["nodes"]:
            b = back.get(l["id"], {"cancelled": 0, "returned": 0, "restocked": 0, "money": 0, "lost": 0})
            edited_out = max(0, l["quantity"] - l["currentQuantity"] - b["cancelled"] - b["returned"]) if not cancelled_all else 0
            cancelled = l["quantity"] if cancelled_all else b["cancelled"] + edited_out
            each = Decimal(l["discountedUnitPriceAfterAllDiscountsSet"]["shopMoney"]["amount"])
            if not o["taxesIncluded"]:
                each *= 1 + sum((Decimal(str(t["rate"] or 0)) for t in l["taxLines"]), Decimal(0))
            sold = l["quantity"] - cancelled
            lines.append(Line(
                _number(l["variant"]["id"]) if l["variant"] else f"gone:{l['sku'] or l['name']}"[:80], l["sku"] or "", l["name"], l["quantity"],
                int((each * 100 * sold).quantize(Decimal(1), ROUND_HALF_UP)), cancelled=cancelled, returned=b["returned"], restocked=b["restocked"],
                refunded=b["money"], lost=b["lost"]))
        shipments = [f["displayStatus"] for f in o["fulfillments"] if f["displayStatus"] != "CANCELED"]
        status = "confirmed"
        if cancelled_all:
            status = "cancelled"
        elif o["displayFulfillmentStatus"] == "FULFILLED":
            status = "delivered" if shipments and all(s == "DELIVERED" for s in shipments) else "dispatched"
        ways, place = o["paymentGatewayNames"], o["shippingAddress"] or {}
        paid = o["displayFinancialStatus"] in ("PAID", "PARTIALLY_REFUNDED", "REFUNDED", "AUTHORIZED")
        return Order(_number(o["id"]), o["name"], when(o["createdAt"]), when(o["updatedAt"]), status, lines,
                     payment="cod" if any(COD.search(w) for w in ways) else "prepaid" if paid else None,
                     pincode=_pincode(place.get("zip")), city=(place.get("city") or "")[:80] or None, state=(place.get("province") or "")[:80] or None)

    # ------------------------------------------------------------------ events

    def verify_event(self, headers: Mapping[str, str], body: bytes) -> Optional[Event]:
        sent = headers.get("x-shopify-hmac-sha256", "")
        if not settings.shopify_client_secret or not hmac.compare_digest(base64.b64encode(_signature(body)), sent.encode()):
            return None
        topic, shop, event_id = (headers.get(f"x-shopify-{h}", "") for h in ("topic", "shop-domain", "webhook-id"))
        try:
            d: Any = json.loads(body or b"{}")
        except ValueError:
            return None
        if not event_id or not isinstance(d, dict):
            return None
        kind, data = "other", {}
        if topic in ("orders/create", "orders/updated", "orders/cancelled") and d.get("id"):
            kind, data = "order", {"order": str(d["id"])}
        elif topic == "refunds/create" and d.get("order_id"):
            kind, data = "order", {"order": str(d["order_id"])}
        elif topic == "inventory_levels/update":
            kind, data = "stock", {"stockRef": str(d.get("inventory_item_id")), "location": str(d.get("location_id")), "available": d.get("available")}
        elif topic == "app/uninstalled":
            kind = "uninstalled"
        elif topic == "customers/data_request":  # the customer's email and phone are in here too, and are not kept
            kind, data = "customer_request", {"orders": [str(x) for x in d.get("orders_requested") or []]}
        elif topic == "customers/redact":
            kind, data = "customer_erase", {"orders": [str(x) for x in d.get("orders_to_redact") or []]}
        elif topic == "shop/redact":
            kind = "shop_erase"
        return Event(event_id, topic, shop, kind, data)


def _pincode(value: Optional[str]) -> Optional[str]:
    digits = re.sub(r"\D", "", value or "")
    return digits if len(digits) == 6 else None
