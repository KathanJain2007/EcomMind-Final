"""A small Amazon and a small Flipkart for tests: they answer the requests the adapters send, in the shapes of the official docs."""
from __future__ import annotations

import base64
import gzip
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, parse_qsl, unquote, urlencode, urlparse

import httpx

from app.config import settings
from app.integrations.channels import base

INDIA = "A21TJRUUN4KGV"
now = lambda: datetime.now(timezone.utc)  # noqa: E731
iso = lambda t=None: (t or now()).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
inr = lambda v: {"amount": f"{v:.2f}", "currencyCode": "INR"}  # noqa: E731


def reply(d, code=200, **h): return httpx.Response(code, json=d, headers=h)


class FakeAmazon:
    host = "sellingpartnerapi-eu.amazon.com"

    def __init__(self):
        # sku -> title, price, units, code
        self.items = {"EAR-001": ["Earbuds", 1499, 10, "DEFAULT"], "PHN-003": ["Phone stand", 349, 0, "AMAZON_IN"], "ODD,9": ["Odd one", 50, 3, "DEFAULT"]}
        self.orders, self.reports, self.docs, self.returns, self.warehouse = {}, [], {}, "", {"PHN-003": 25, "NOBODY": 4}
        self.seen, self.queue, self.token, self.refresh, self.n, self.patches, self.pending = [], [], "Atza|1", "Atzr|1", 1, [], 1
        self.seller, self.referral, self.per_page = "A1SELLER", 0.08, 20

    def oauth(self, r):
        f = dict(parse_qsl(r.content.decode()))
        assert (f["client_id"], f["client_secret"]) == ("amzn-client", "amzn-secret")
        if f["grant_type"] == "refresh_token" and f["refresh_token"] != self.refresh:
            return reply({"error": "invalid_grant"}, 400)
        self.n += 1
        self.token = f"Atza|{self.n}"
        return reply({"access_token": self.token, "refresh_token": self.refresh, "token_type": "bearer", "expires_in": 3600})

    def __call__(self, r: httpx.Request) -> httpx.Response:
        if r.url.host == "api.amazon.com":
            return self.oauth(r)
        if r.url.host == "reports.example":
            assert "x-amz-access-token" not in r.headers
            return httpx.Response(200, content=self.docs[r.url.path[1:]])
        assert r.url.host == self.host and r.url.scheme == "https"
        if r.headers["x-amz-access-token"] != self.token:
            return reply({"errors": [{"code": "Unauthorized", "message": "The access token you provided has expired."}]}, 403)
        path, q = unquote(r.url.raw_path.decode().split("?")[0]), dict(r.url.params)
        self.seen.append((r.method, path, q))
        if self.queue and self.queue[0][0] in path:
            return self.queue.pop(0)[1]
        body = json.loads(r.content) if r.content else None
        if path.startswith("/listings/2021-08-01/items/"):
            return self.listings(r.method, path.split("/")[4:], q, body)
        if path == "/orders/2026-01-01/orders":
            assert "BUYER" not in q["includedData"] and "RECIPIENT" not in q["includedData"]
            rows = [o for o in self.orders.values() if o["lastUpdatedTime"] >= q["lastUpdatedAfter"]]
            return reply({"orders": rows, "pagination": {}})
        if path == "/fba/inventory/v1/summaries":
            rows = [{"sellerSku": k, "totalQuantity": n + 5, "inventoryDetails": {"fulfillableQuantity": n}} for k, n in self.warehouse.items()]
            k = int(q.get("nextToken") or 0)
            return reply({"payload": {"inventorySummaries": rows[k:k + 1]}, "pagination": {"nextToken": str(k + 1)} if k + 1 < len(rows) else {}})
        if path == "/products/fees/v0/feesEstimate":
            return reply([{"Status": "Success", "FeesEstimateIdentifier": {"SellerInputIdentifier": x["FeesEstimateRequest"]["Identifier"]}, "FeesEstimate": {
                "FeeDetailList": [{"FeeType": "ReferralFee", "FinalFee": {"CurrencyCode": "INR", "Amount": round(
                    x["FeesEstimateRequest"]["PriceToEstimateFees"]["ListingPrice"]["Amount"] * self.referral, 2)}}]}} for x in body])
        if path == "/reports/2021-06-30/reports" and r.method == "POST":
            return reply({"reportId": "RET1"}, 202)
        if path == "/reports/2021-06-30/reports":
            return reply({"reports": [{"reportId": i, "reportDocumentId": f"doc-{i}", "createdTime": iso()} for i in self.reports]})
        if path == "/reports/2021-06-30/reports/RET1":
            self.pending -= 1
            if self.pending >= 0:
                return reply({"reportId": "RET1", "processingStatus": "IN_PROGRESS"})
            self.docs["ret"] = self.returns.encode()
            return reply({"reportId": "RET1", "processingStatus": "DONE", "reportDocumentId": "ret"})
        if path.startswith("/reports/2021-06-30/documents/"):
            i = path.rsplit("/", 1)[-1]
            zipped = {"compressionAlgorithm": "GZIP"} if i != "ret" else {}
            return reply({"reportDocumentId": i, "url": f"https://reports.example/{i}", **zipped})
        raise AssertionError(f"unexpected {r.method} {path}")

    def one(self, sku):
        title, price, units, code = self.items[sku]
        return {"sku": sku, "summaries": [{"marketplaceId": INDIA, "asin": "B0" + sku[:3], "itemName": title, "createdDate": "2026-01-01T00:00:00Z"}],
                "offers": [{"marketplaceId": INDIA, "offerType": "B2C", "price": {"currencyCode": "INR", "amount": f"{price}"}}],
                "fulfillmentAvailability": [{"fulfillmentChannelCode": code, **({"quantity": units} if code == "DEFAULT" else {})}]}

    def listings(self, method, path, q, body):
        assert q["marketplaceIds"] == INDIA
        if path[0] != self.seller:
            return reply({"errors": [{"code": "Unauthorized", "message": "Access to requested resource is denied."}]}, 403)
        if method == "PATCH":
            p = body["patches"][0]
            self.patches.append((path[1], p["path"], p["value"][0]))
            assert p["op"] == "merge" and body["productType"] == "PRODUCT"
            if p["path"].endswith("fulfillment_availability"):
                self.items[path[1]][2] = p["value"][0]["quantity"]
            elif p["value"][0]["our_price"][0]["schedule"][0]["value_with_tax"] > 5000:
                return reply({"sku": path[1], "status": "INVALID", "issues": [{"severity": "ERROR", "message": "Price is above the maximum retail price."}]})
            else:
                self.items[path[1]][1] = p["value"][0]["our_price"][0]["schedule"][0]["value_with_tax"]
            return reply({"sku": path[1], "status": "ACCEPTED", "submissionId": "1", "issues": []})
        if len(path) > 1:
            return reply(self.one(path[1]))
        keys = [s for s in q["identifiers"].split(",") if s in self.items] if "identifiers" in q else list(self.items)
        k = int(q.get("pageToken") or 0)
        nxt = {"nextToken": str(k + self.per_page)} if k + self.per_page < len(keys) else {}
        return reply({"numberOfResults": len(keys), "pagination": nxt, "items": [self.one(s) for s in keys[k:k + self.per_page]]})

    def sell(self, oid, lines, *, by="MERCHANT", state="UNSHIPPED", at=None, pay="CashOnDelivery"):
        items = []
        for k, (sku, n) in enumerate(lines):
            title, price, _, code = self.items[sku]
            if by == "MERCHANT":
                self.items[sku][2] -= n
            net = round(price * n / 1.18, 2)
            items.append({"orderItemId": f"{oid}-{k}", "quantityOrdered": n, "product": {"sellerSku": sku, "asin": "B0", "title": title},
                          "fulfillment": {"quantityFulfilled": 0, "quantityUnfulfilled": n},
                          "proceeds": {"breakdowns": [{"type": "ITEM", "subtotal": inr(net)}, {"type": "SHIPPING", "subtotal": inr(40)}, {
                              "type": "TAX", "subtotal": inr(price * n - net + 7), "detailedBreakdowns": [
                                  {"subtype": "ITEM", "value": inr(price * n - net)}, {"subtype": "SHIPPING", "value": inr(7)}]}]}})
        self.orders[oid] = {"orderId": oid, "createdTime": iso(at), "lastUpdatedTime": iso(at), "salesChannel": {"channelName": "AMAZON", "marketplaceId": INDIA},
                            "fulfillment": {"fulfillmentStatus": state, "fulfilledBy": by}, "payment": {"paymentExecutions": [{"paymentMethod": pay}]},
                            "orderItems": items}
        return self.orders[oid]

    def settle(self, report, sid, rows):
        """rows: (transaction type, order, amount type, description, amount)"""
        head = "settlement-id\tdeposit-date\ttotal-amount\ttransaction-type\torder-id\tamount-type\tamount-description\tamount\n"
        text = head + f"{sid}\t{now():%Y-%m-%d}\t1\t\t\t\t\t\n" + "".join(f"{sid}\t\t\t" + "\t".join(map(str, r)) + "\n" for r in rows)
        self.reports.append(report)
        self.docs[f"doc-{report}"] = gzip.compress(text.encode())
        return text


class FakeFlipkart:
    host = "api.flipkart.net"

    def __init__(self):
        # sku -> listing id, title, price, mrp, {location: units}, profile
        self.items = {"EAR-001": ["LST1", "Earbuds", 1499, 1999, {"loc-a": 6, "loc-b": 4}, "NON_FBF"], "PHN-003": ["LST2", "Phone stand", 349, 499, {"w": 9}, "FBF"],
                      "OLD-1": ["LST9", "Old", 10, 20, {"loc-a": 1}, "NON_FBF"]}
        self.archived, self.orders, self.returns, self.seen, self.queue = {"OLD-1"}, {}, [], [], []
        self.token, self.refresh, self.n, self.per_unit, self.expires = "fk-1", "fkr-1", 1, True, 5184000

    def __call__(self, r: httpx.Request) -> httpx.Response:
        assert r.url.host == self.host and r.url.scheme == "https"
        path, q = r.url.path, dict(r.url.params)
        if path == "/oauth-service/oauth/token":
            assert r.headers["authorization"] == "Basic " + base64.b64encode(b"fk-app:fk-secret").decode()
            if q["grant_type"] == "refresh_token" and q["refresh_token"] != self.refresh:
                return reply({"error": "invalid_grant"}, 400)
            self.n += 1
            self.token = f"fk-{self.n}"
            return reply({"access_token": self.token, "refresh_token": self.refresh, "expires_in": self.expires, "refresh_token_expires_in": 15552000, "scope": "Seller_Api"})
        if r.headers["authorization"] != f"Bearer {self.token}":
            return reply({"error": "unauthorized"}, 401)
        path = path.removeprefix("/sellers")
        self.seen.append((r.method, path, q))
        if self.queue and self.queue[0][0] in path:
            return self.queue.pop(0)[1]
        body = json.loads(r.content) if r.content else {}
        if path == "/listings/v3/search":
            return reply({"has_more": False, "next_page_id": None, "listings": [{"listing_id": v[0], "product_id": "P" + v[0], "sku_id": k} for k, v in self.items.items()]})
        if path == "/listings/v3/details":
            assert len(body["sku_ids"]) <= 10
            return reply({"available": {k: self.one(k) for k in body["sku_ids"] if k in self.items}, "unavailable": [], "invalid": []})
        if path == "/listings/v3/update/inventory":
            for sku, x in body.items():
                self.items[sku][4].update({l["id"]: l["inventory"] for l in x["locations"]})
            return reply({sku: {"status": "success"} for sku in body})
        if path == "/listings/v3/update/price":
            for sku, x in body.items():
                assert isinstance(x["price"]["selling_price"], int)
                self.items[sku][2] = x["price"]["selling_price"]
            return reply({sku: {"status": "success"} for sku in body})
        if path == "/v3/shipments/filter/":
            f = body["filter"]
            return self.page([s for s in self.orders.values() if self.fits(s, f)], 0)
        if path == "/v3/shipments/filter/next":
            return self.page([s for s in self.orders.values() if s["type"] == "preDispatch"], int(q["at"]))
        if path == "/v3/shipments":
            ids = q["orderItemIds"].split(",")
            return reply({"shipments": [s for s in self.orders.values() if s["orderItems"][0]["orderItemId"] in ids]})
        if path == "/v2/returns":
            return reply({"hasMore": False, "returnItems": [x for x in self.returns if x["source"] == q["source"]]})
        raise AssertionError(f"unexpected {r.method} {path}")

    @staticmethod
    def fits(s, f):
        i = s["orderItems"][0]
        if s["type"] != f["type"] or i["status"] not in f["states"]:
            return False
        if f["type"] == "preDispatch":
            return s["hold"] == f["hold"]
        if f["type"] == "cancelled":
            return s["by"] == f["cancellationType"] and f["cancellationDate"]["from"] <= i["cancellationDate"]
        return f["shipmentTypes"] == ["NORMAL"] and f["orderDate"]["from"] <= i["orderDate"] <= f["orderDate"]["to"]

    def page(self, rows, k):
        more = k + 1 < len(rows)
        return reply({"shipments": rows[k:k + 1], "hasMore": more, "nextPageUrl": f"/v3/shipments/filter/next?at={k + 1}" if more else None})

    def one(self, sku):
        lid, title, price, mrp, places, profile = self.items[sku]
        return {"listing_id": lid, "product_id": "P" + lid, "product_title": title, "price": {"mrp": mrp, "flipkart_selling_price": price, "currency": "INR"},
                "listing_status": "ACTIVE", "fulfillment_profile": profile, "archived_status": "ARCHIVED" if sku in self.archived else "NONE",
                "locations": [{"id": k, "status": "ENABLED", "inventory": n} for k, n in places.items()] + [{"id": "off", "status": "DISABLED", "inventory": 99}]}

    def sell(self, oid, sku, n=1, *, at=None, hold=False, part=""):
        lid, title, price, _, places, _ = self.items[sku]
        first = next(iter(places))
        places[first] -= n
        t = (at or now()).strftime("%Y-%m-%dT%H:%M:%S+00:00")
        self.orders[f"S{oid}{part}"] = {"shipmentId": f"S{oid}{part}", "type": "preDispatch", "hold": hold, "updatedAt": t, "by": None, "orderItems": [{
            "orderId": f"OD{oid}", "orderItemId": f"I{oid}", "sku": sku, "listingId": lid, "title": title, "quantity": n, "orderDate": t, "status": "APPROVED",
            "isReplacement": False, "courierReturn": False, "priceComponents": {"sellingPrice": price if self.per_unit else price * n}}]}
        return self.orders[f"S{oid}{part}"]

    def move(self, s, status, by="buyerCancellation"):
        i, t = s["orderItems"][0], now().strftime("%Y-%m-%dT%H:%M:%S+00:00")
        s["type"] = {"CANCELLED": "cancelled", "SHIPPED": "postDispatch", "DELIVERED": "postDispatch"}.get(status, "returned")
        i["status"], s["updatedAt"], s["by"], i["cancellationDate"] = status, t, by, t


def install(monkeypatch, *fakes):
    """Requests go to whichever of the pretend channels has that address."""
    hosts = {}
    for f in fakes:
        for h in {"FakeAmazon": (FakeAmazon.host, "api.amazon.com", "reports.example"), "FakeFlipkart": (FakeFlipkart.host,)}.get(
                type(f).__name__, ("asha-crafts.myshopify.com",)):
            hosts[h] = f
    for k, v in {"amazon_app_id": "amzn1.sp.app", "amazon_client_id": "amzn-client", "amazon_client_secret": "amzn-secret", "flipkart_app_id": "fk-app",
                 "flipkart_app_secret": "fk-secret", "public_url": "https://ecommind.test"}.items():
        monkeypatch.setattr(settings, k, v)
    monkeypatch.setattr(base, "transport", httpx.MockTransport(lambda r: hosts[r.url.host](r)))


def connect(client, channel, **params):
    url = client.post(f"/api/channels/{channel}/connect", json={}).json()["url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    back = {"spapi_oauth_code": "one-time", "selling_partner_id": "A1SELLER"} if channel == "amazon" else {"code": "one-time"}
    r = client.get(f"/api/channels/{channel}/callback?" + urlencode({"state": state, **back, **params}), follow_redirects=False)
    return url, r.headers["location"]
