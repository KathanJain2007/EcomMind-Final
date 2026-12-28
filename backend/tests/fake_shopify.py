"""A small Shopify for tests: it answers the exact requests the adapter sends, in the shapes shopify.dev documents."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse

import httpx

from app.config import settings
from app.integrations.channels import base

SHOP, SECRET = "asha-crafts.myshopify.com", "shpss_test"
stamp = lambda t=None: (t or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731


def money(x): return {"shopMoney": {"amount": str(x)}}


class FakeShopify:
    def __init__(self):
        # variant -> sku, title, price, {location: units}
        self.variants = {"11": ["EAR-001", "Earbuds", "1499.00", {"1": 60, "2": 40}], "12": ["PHN-003", "Phone stand", "349.00", {"1": 5}],
                         "13": ["", "Gift wrap", "20.00", None]}
        self.contacts = {}
        self.orders, self.refunds, self.seen, self.subs, self.queue = {}, {}, [], [], []
        self.shop = {"name": "Asha Crafts", "myshopifyDomain": SHOP, "currencyCode": "INR", "taxesIncluded": True}
        self.scope = "write_inventory,read_orders,read_products"
        self.token, self.refresh, self.n, self.per_page, self.before_set = "shpat_1", "shprt_1", 1, 50, None

    def __call__(self, r: httpx.Request) -> httpx.Response:
        assert r.url.host == SHOP and r.url.scheme == "https"
        if r.url.path == "/admin/oauth/access_token":
            return self._oauth(dict(parse_qsl(r.content.decode())))
        assert r.url.path == "/admin/api/2026-10/graphql.json"
        if r.headers["x-shopify-access-token"] != self.token:
            return httpx.Response(401, json={"errors": "[API] Invalid API key or access token"})
        if self.queue:
            return self.queue.pop(0)
        body = json.loads(r.content)
        name = next(k for k in ("productVariantsBulkUpdate", "productVariants", "inventorySetQuantities", "webhookSubscriptionCreate", "appUninstall",
                                "customAttributes", "refund(id", "refunds(first: 20)", "nodes(ids", "orders(first", "order(id", "shop {") if k in body["query"])
        self.seen.append(name)
        d = getattr(self, "_" + "".join(c for c in name.split("(")[0] if c.isalpha()))(body["variables"])
        return httpx.Response(200, json={"data": d, "extensions": {"cost": {"requestedQueryCost": 50, "throttleStatus": {
            "maximumAvailable": 2000, "currentlyAvailable": 1900, "restoreRate": 100}}}})

    def _oauth(self, f):
        assert (f["client_id"], f["client_secret"]) == ("app-key", SECRET)
        if f.get("grant_type") == "refresh_token":
            if f["refresh_token"] != self.refresh:
                return httpx.Response(401, json={"error": "invalid_grant"})
        else:
            assert f["code"] == "one-time" and f["expiring"] == "1"
        self.n += 1
        self.token, self.refresh = f"shpat_{self.n}", f"shprt_{self.n}"
        return httpx.Response(200, json={"access_token": self.token, "scope": self.scope, "expires_in": 3600, "refresh_token": self.refresh,
                                         "refresh_token_expires_in": 7776000})

    def _shop(self, v): return {"shop": self.shop}
    def _appUninstall(self, v): return {"appUninstall": {"userErrors": []}}

    def _webhookSubscriptionCreate(self, v):
        self.subs.append((v["topic"], v["sub"]["uri"]))
        return {"webhookSubscriptionCreate": {"userErrors": []}}

    def _variant(self, i):
        sku, title, price, levels = self.variants[i]
        nodes = [{"location": {"id": f"gid://shopify/Location/{l}", "isActive": True, "fulfillsOnlineOrders": True, "isFulfillmentService": False},
                  "quantities": [{"quantity": n}]} for l, n in (levels or {}).items()]
        nodes.append({"location": {"id": "gid://shopify/Location/9", "isActive": True, "fulfillsOnlineOrders": True, "isFulfillmentService": True},
                      "quantities": [{"quantity": 500}]})  # a courier's warehouse: not the seller's own count
        return {"id": f"gid://shopify/ProductVariant/{i}", "sku": sku, "displayName": title, "price": price, "compareAtPrice": None,
                "product": {"id": f"gid://shopify/Product/{i}0"},
                "inventoryItem": {"id": f"gid://shopify/InventoryItem/{i}5", "tracked": levels is not None, "inventoryLevels": {"nodes": nodes}}}

    def _page(self, rows, after):
        start = int(after or 0)
        end = start + self.per_page
        return {"pageInfo": {"hasNextPage": end < len(rows), "endCursor": str(end)}, "nodes": rows[start:end]}

    def _productVariants(self, v): return {"productVariants": self._page([self._variant(i) for i in self.variants], v["after"])}
    def _nodes(self, v): return {"nodes": [self._variant(i) if (i := g.rsplit("/", 1)[-1]) in self.variants else None for g in v["ids"]]}

    def _inventorySetQuantities(self, v):
        if self.before_set:
            hook, self.before_set = self.before_set, None
            hook()
        i, errors = v["input"], []
        assert v["key"] and i["name"] == "available"
        for n, q in enumerate(i["quantities"]):
            levels = self.variants[q["inventoryItemId"].rsplit("/", 1)[-1][:-1]][3]
            if levels[q["locationId"].rsplit("/", 1)[-1]] != q["changeFromQuantity"]:
                errors.append({"code": "CHANGE_FROM_QUANTITY_STALE", "field": ["input", "quantities", str(n), "changeFromQuantity"], "message": "stale"})
        for q in i["quantities"] if not errors else ():
            self.variants[q["inventoryItemId"].rsplit("/", 1)[-1][:-1]][3][q["locationId"].rsplit("/", 1)[-1]] = q["quantity"]
        return {"inventorySetQuantities": {"userErrors": errors}}

    def _productVariantsBulkUpdate(self, v):
        for x in v["variants"]:
            self.variants[x["id"].rsplit("/", 1)[-1]][2] = x["price"]
        return {"productVariantsBulkUpdate": {"userErrors": []}}

    def _orders(self, v):
        since = v["query"].split("'")[1]
        rows = sorted((o for o in self.orders.values() if o["updatedAt"] >= since), key=lambda o: o["updatedAt"])
        return {"orders": self._page(rows, v["after"])}

    def _customAttributes(self, v):
        o = self.orders[v["id"].rsplit("/", 1)[-1]]
        due = sum(float(l["discountedUnitPriceAfterAllDiscountsSet"]["shopMoney"]["amount"]) * l["quantity"] for l in o["lineItems"]["nodes"]) + 50
        return {"order": {"phone": None, "shippingAddress": {"phone": None}, "customAttributes": [], "totalOutstandingSet": money(due),
                          "lineItems": o["lineItems"], **self.contacts.get(v["id"].rsplit("/", 1)[-1], {})}}

    def _order(self, v): return {"order": self.orders.get(v["id"].rsplit("/", 1)[-1])}

    def _refunds(self, v):
        lines = self.refunds.get(v["id"].rsplit("/", 1)[-1], [])
        return {"order": {"refunds": [{"id": "gid://shopify/Refund/1", "refundLineItems": {"pageInfo": {"hasNextPage": len(lines) > 5}, "nodes": lines[:5]}}]}}

    def _refund(self, v):
        lines = next(iter(self.refunds.values()))
        start = int(v["after"] or 0)
        return {"refund": {"refundLineItems": {"pageInfo": {"hasNextPage": start + 4 < len(lines), "endCursor": str(start + 4)}, "nodes": lines[start:start + 4]}}}

    # ------------------------------------------------- what happens in the store
    def sell(self, oid, lines, *, cod=True, at=None, unit=None):
        """Lines are (variant, units). The store's own stock goes down, as it would."""
        nodes = []
        for k, (i, n) in enumerate(lines):
            sku, title, price, levels = self.variants[i]
            if levels:
                levels["1"] -= n
            nodes.append({"id": f"gid://shopify/LineItem/{oid}{k}", "sku": sku, "name": title, "quantity": n, "currentQuantity": n,
                          "variant": {"id": f"gid://shopify/ProductVariant/{i}"}, "discountedUnitPriceAfterAllDiscountsSet": money(unit or price), "taxLines": []})
        self.orders[oid] = {
            "id": f"gid://shopify/Order/{oid}", "name": f"#{oid}", "createdAt": stamp(at), "updatedAt": stamp(at), "cancelledAt": None, "taxesIncluded": True,
            "displayFinancialStatus": "PENDING" if cod else "PAID", "displayFulfillmentStatus": "UNFULFILLED",
            "paymentGatewayNames": ["Cash on Delivery (COD)"] if cod else ["Razorpay"],
            "shippingAddress": {"city": "Jaipur", "province": "Rajasthan", "zip": "302 001"}, "fulfillments": [], "refunds": [],
            "lineItems": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}
        return self.orders[oid]

    def refund(self, oid, k, n, how, amount="0"):
        o = self.orders[oid]
        o["refunds"], o["updatedAt"] = [{"id": "gid://shopify/Refund/1"}], stamp()
        line = o["lineItems"]["nodes"][k]
        line["currentQuantity"] -= n
        if how in ("CANCEL", "RETURN"):
            self.variants[line["variant"]["id"].rsplit("/", 1)[-1]][3]["1"] += n
        self.refunds.setdefault(oid, []).append({"quantity": n, "restockType": how, "lineItem": {"id": line["id"]}, "subtotalSet": money(amount),
                                                 "totalTaxSet": money(0)})


def install(monkeypatch) -> FakeShopify:
    fake = FakeShopify()
    monkeypatch.setattr(settings, "shopify_client_id", "app-key")
    monkeypatch.setattr(settings, "shopify_client_secret", SECRET)
    monkeypatch.setattr(settings, "public_url", "https://ecommind.test")
    monkeypatch.setattr(base, "transport", httpx.MockTransport(fake))
    return fake


def signed(**params) -> str:
    """The query Shopify comes back with."""
    p = {"code": "one-time", "shop": SHOP, "timestamp": "1735000000", "host": "YWRtaW4", **params}
    text = "&".join(f"{k}={v}" for k, v in sorted(p.items()))
    return urlencode({**p, "hmac": hmac.new(SECRET.encode(), text.encode(), hashlib.sha256).hexdigest()})


def connect(client, price=False, **params):
    url = client.post("/api/channels/shopify/connect", json={"shop": "asha-crafts", "priceUpdates": price}).json()["url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    r = client.get("/api/channels/shopify/callback?" + signed(**{"state": state, **params}), follow_redirects=False)
    return url, r.headers["location"]


def event(client, topic, payload, event_id, secret=SECRET):
    body = json.dumps(payload).encode()
    sign = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
    return client.post("/api/channels/shopify/events", content=body, headers={
        "X-Shopify-Hmac-Sha256": sign, "X-Shopify-Topic": topic, "X-Shopify-Shop-Domain": SHOP, "X-Shopify-Webhook-Id": event_id}).status_code
