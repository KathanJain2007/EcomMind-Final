"""A pretend sales channel, to test the shared connection code without any real one. It answers as "shopify"."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from app import db as dbmod
from app.integrations import channels
from app.integrations.channels.base import Adapter, Event, Grant, Item, Line, Order, Page, Pushed, Refused
from app.services import channel_sync

NOW = lambda: datetime.now(timezone.utc)  # noqa: E731


class FakeChannel(Adapter):
    id, name, needs_shop, guards_stock, steps = "shopify", "Shopify Storefront", True, True, ("returns",)

    def __init__(self):
        self.items = {"v1": ["EAR-001", "Earbuds", 149900, 100], "v2": ["PHN-003", "Phone stand", 34900, 5], "v9": ["ODD-9", "Unknown thing", 5000, 3]}
        self.orders, self.returns = {}, []
        self.pushes, self.calls, self.fail = [], [], {}
        self.shop, self.expires, self.per_page, self.on_push = "asha-shop", NOW() + timedelta(days=1), 50, None

    def configured(self): return True
    def clean_shop(self, shop): return shop.strip().lower()
    def authorise_url(self, shop, state, back_to, want_price): return "https://fake.test/ok?" + urlencode({"state": state, "back": back_to})

    def _call(self, what):
        self.calls.append(what)
        if self.fail.get(what):
            raise self.fail[what]

    def finish(self, params, raw_query, shop, back_to):
        self._call("finish")
        return Grant("secret-access", "secret-refresh", self.expires, None, "read write", self.shop, "Asha Shop", {"location": "L1"})

    def refresh(self, shop, refresh_token):
        self._call("refresh")
        assert refresh_token.startswith("secret-refresh")
        self.expires = NOW() + timedelta(days=1)
        return Grant("secret-access-2", "secret-refresh-2", self.expires)

    def pull_products(self, link, page):
        self._call("products")
        ids = list(self.items)[int(page or 0):][:self.per_page]
        end = int(page or 0) + self.per_page
        return Page([Item(i, *self.items[i][:2], self.items[i][2], self.items[i][3], data={"stockRef": f"inv-{i}"}) for i in ids],
                    str(end) if end < len(self.items) else None)

    def pull_orders(self, link, since, page):
        self._call("orders")
        rows = sorted((o for o in self.orders.values() if o.updated_at >= since), key=lambda o: o.updated_at)
        start = int(page or 0)
        return Page(rows[start:start + self.per_page], str(start + self.per_page) if start + self.per_page < len(rows) else None)

    def pull_order(self, link, outside_id):
        self._call("order")
        if outside_id not in self.orders:
            raise Refused("No such order.")
        return self.orders[outside_id]

    def pull_returns(self, link, since, page): return Page(list(self.returns))

    def read_stock(self, link, items):
        self._call("read")
        return {i.item_id: self.items[i.item_id][3] for i in items if i.item_id in self.items}

    def push_stock(self, link, items):
        self._call("stock")
        if self.on_push:
            self.on_push()
        out = []
        for i in items:
            if self.items[i.item_id][3] != i.expected:
                out.append(Pushed(i.item_id, False, "The quantity changed in the store.", retry=True))
                continue
            self.items[i.item_id][3] = i.value
            self.pushes.append(("stock", i.item_id, i.value))
            out.append(Pushed(i.item_id, True))
        return out

    def push_price(self, link, items):
        self._call("price")
        for i in items:
            self.items[i.item_id][2] = i.value
            self.pushes.append(("price", i.item_id, i.value))
        return [Pushed(i.item_id, True) for i in items]

    def verify_event(self, headers, body):
        import json
        if headers.get("x-sign") != "good":
            return None
        d = json.loads(body)
        return Event(d["id"], d["kind"], d.get("shop", self.shop), d["kind"], d.get("data", {}))

    def disconnect(self, link): self._call("disconnect")

    # ---------------------------------------------------- helpers for tests
    def sell(self, ref, lines, *, at=None, status="confirmed", here=True, **kw):
        """An order placed there: lines are (item, units) or Line. The channel's own stock goes down too."""
        at = at or NOW()
        made = [l if isinstance(l, Line) else Line(l[0], self.items[l[0]][0], self.items[l[0]][1], l[1], self.items[l[0]][2] * l[1]) for l in lines]
        for l in made if here else ():
            self.items[l.item_id][3] -= l.quantity
        self.orders[ref] = Order(ref, f"#{ref}", at, kw.pop("updated", at), status, made, **kw)
        return self.orders[ref]


def install(monkeypatch) -> FakeChannel:
    fake = FakeChannel()
    monkeypatch.setitem(channels.ADAPTERS, "shopify", fake)
    return fake


def connect(client, channel="shopify"):
    from urllib.parse import parse_qs, urlparse
    r = client.post(f"/api/channels/{channel}/connect", json={"shop": "asha-shop"})
    assert r.status_code == 200, r.text
    state = parse_qs(urlparse(r.json()["url"]).query)["state"][0]
    r = client.get(f"/api/channels/{channel}/callback", params={"state": state, "code": "abc"}, follow_redirects=False)
    assert r.status_code == 303 and "connected=1" in r.headers["location"], r.headers.get("location")
    return state


def sync(client, channel="shopify"):
    r = client.post(f"/api/channels/{channel}/sync")
    assert r.status_code == 200, r.text
    return r.json()


def conn_id(channel="shopify"):
    from app.models import ChannelConnection
    from sqlalchemy import select
    with dbmod.SessionLocal() as s:
        return s.scalar(select(ChannelConnection.id).where(ChannelConnection.channel == channel))


def background(trigger="change", channel="shopify", **kw):
    return channel_sync.run(dbmod.SessionLocal, conn_id(channel), trigger, **kw)
