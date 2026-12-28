"""What a sales channel has to provide so EcomMind can sync with it.

An adapter only talks to its channel: it turns the channel's answers into the plain records below. It never
touches the database. services/channel_sync.py calls it, always outside a database transaction, and
services/intake.py decides what an order does to stock.
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Optional

import httpx

TIMEOUT = 12.0
transport: Optional[httpx.BaseTransport] = None  # tests replace this; it is the only way out to the network


# ------------------------------------------------------------------ what can go wrong

class ChannelError(Exception):
    """``message`` is shown to the seller, so it must be plain and hold nothing secret."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class AccessLost(ChannelError):
    """The channel no longer accepts our access: only the seller can fix it, by connecting again."""


class TryLater(ChannelError):
    """Busy, limited or down: the same call can work later."""

    def __init__(self, message: str, seconds: float = 60):
        super().__init__(message)
        self.seconds = seconds


class Refused(ChannelError):
    """The channel understood and said no. Sending the same thing again won't help."""


# ------------------------------------------------------------------ plain records

@dataclass
class Grant:
    """What a channel gives when a seller authorises EcomMind, or when a token is refreshed."""
    access_token: str
    refresh_token: Optional[str] = None
    expires_at: Optional[datetime] = None
    refresh_expires_at: Optional[datetime] = None
    scopes: str = ""
    shop_id: str = ""
    shop_name: str = ""
    details: dict = field(default_factory=dict)
    items: list = field(default_factory=list)  # some of its item ids, when the channel doesn't say which account this is


@dataclass
class Item:
    item_id: str
    sku: str
    title: str
    price: Optional[int]  # paise
    quantity: Optional[int]
    fulfilled_by: str = "seller"  # seller | channel
    mrp: Optional[int] = None
    data: dict = field(default_factory=dict)


@dataclass
class Line:
    """One product in an order. Units: ``quantity`` ordered, of which ``cancelled`` never sold and ``returned`` came
    back. ``restocked`` is how many of the returned units can be sold again."""
    item_id: str
    sku: str
    title: str
    quantity: int
    amount: int  # paise the customer pays for the units that weren't cancelled, GST included, after discounts
    cancelled: int = 0
    returned: int = 0
    restocked: int = 0
    refunded: int = 0  # paise
    lost: int = 0  # cancelled units the channel says did not go back on the shelf


@dataclass
class Order:
    outside_id: str  # the channel's own id
    ref: str  # the number the seller sees, also in exported files
    placed_at: datetime
    updated_at: datetime
    status: str  # confirmed | dispatched | delivered | cancelled | returned | rto
    lines: list[Line]
    payment: Optional[str] = None  # prepaid | cod
    pincode: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    fulfilled_by: str = "seller"

    def as_json(self) -> dict:
        d = asdict(self)
        d["placed_at"], d["updated_at"] = self.placed_at.isoformat(), self.updated_at.isoformat()
        return d

    @staticmethod
    def from_json(d: Mapping[str, Any]) -> "Order":
        d = dict(d)
        d["placed_at"], d["updated_at"] = datetime.fromisoformat(d["placed_at"]), datetime.fromisoformat(d["updated_at"])
        d["lines"] = [Line(**x) for x in d["lines"]]
        return Order(**d)


@dataclass
class Contact:
    """Whom to ask about one cash order, and what they ordered. Read only when an order must be confirmed."""
    phone: Optional[str] = field(repr=False)
    agreed: bool  # the customer ticked the shop's box about order messages
    item: str
    amount: Optional[int]  # paise still to be paid for the whole order


@dataclass
class Return:
    """Units of an order coming back, on channels that report returns apart from orders. ``units`` is the total so far."""
    outside_id: str  # the order's
    item_id: str
    units: int
    restocked: int
    kind: str = "returned"  # returned | rto
    at: Optional[datetime] = None
    refunded: int = 0
    line_id: str = ""


@dataclass
class Page:
    rows: list
    next: Optional[str] = None  # hand this back to get the page after it
    wait: float = 0  # seconds until the next page can be ready, when the channel still has to prepare it


@dataclass
class Push:
    """Set one item's stock or price on the channel. ``expected`` is the quantity read there just before."""
    item_id: str
    sku: str
    value: int  # units, or paise
    data: dict
    expected: Optional[int] = None
    title: str = ""


@dataclass
class Pushed:
    item_id: str
    ok: bool
    message: str = ""
    retry: bool = False  # worth sending again later


@dataclass
class Event:
    event_id: str
    topic: str
    shop_id: str
    kind: str  # order | stock | uninstalled | customer_request | customer_erase | shop_erase | other
    data: dict = field(default_factory=dict)


@dataclass
class Link:
    """An open connection to one seller's account, with the token already decrypted. Never logged or stored."""
    shop_id: str
    token: str
    details: dict
    deadline: float = 0.0  # time.monotonic() when the caller must be done
    scratch: dict = field(default_factory=dict)  # for the adapter to remember something until the end of this pass

    def __repr__(self) -> str:
        return f"Link({self.shop_id})"

    def left(self) -> float:
        return self.deadline - time.monotonic() if self.deadline else 60.0


# ------------------------------------------------------------------ the adapter

class Adapter:
    id = ""
    name = ""
    needs_shop = False  # the seller has to say which shop first
    first_orders = timedelta(days=30)  # how far back the first sync reads
    orders_every = timedelta(0)  # shortest time between two reads of the order list
    push_batch = 10
    guards_stock = False  # can refuse a stock push when the quantity there has changed since it was read
    names_account = True  # says which account was connected; otherwise it is recognised by its items
    gives_place = True  # says which pincode an order goes to, which COD risk scoring needs
    # What it can do beyond listings, orders and updates: returns, follow, warehouse, settlements,
    # fees, returns_report (returns that the channel prepares as a report, read once a day).
    steps: tuple[str, ...] = ()

    def configured(self) -> bool:
        raise NotImplementedError

    def clean_shop(self, shop: str) -> str:
        return ""

    def authorise_url(self, shop: str, state: str, back_to: str, want_price: bool) -> str:
        raise NotImplementedError

    def finish(self, params: Mapping[str, str], raw_query: str, shop: str, back_to: str) -> Grant:
        """Check what came back and swap the code for tokens."""
        raise NotImplementedError

    def refresh(self, shop: str, refresh_token: str) -> Grant:
        raise NotImplementedError

    def refresh_early(self) -> timedelta:
        return timedelta(minutes=10)

    def can_push_price(self, scopes: str) -> bool:
        return True

    def after_connect(self, link: Link, events_url: str) -> None:
        """Ask the channel to send events, where it can."""

    def pull_products(self, link: Link, page: Optional[str]) -> Page:
        raise NotImplementedError

    def pull_orders(self, link: Link, since: datetime, page: Optional[str]) -> Page:
        raise NotImplementedError

    def pull_order(self, link: Link, outside_id: str) -> Optional[Order]:
        raise NotImplementedError

    def pull_contact(self, link: Link, outside_id: str) -> Optional[Contact]:
        """Only for channels whose customers the seller may message."""
        return None

    def pull_known(self, link: Link, outside_ids: list[str]) -> list[Order]:
        """These orders as they stand now. For adapters with the step "follow", which can't list what changed."""
        raise NotImplementedError

    def pull_returns(self, link: Link, since: datetime, page: Optional[str]) -> Page:
        return Page([])

    def read_stock(self, link: Link, items: list[Push]) -> dict[str, int]:
        return {}

    @staticmethod
    def spread(levels: dict[str, int], value: int) -> dict[str, int]:
        """What each location should hold so the total is ``value``: the first one (Shopify's oldest) takes the change, and
        the others only when that one can't give enough."""
        new, order = dict(levels), sorted(levels, key=lambda k: (len(k), k))
        new[order[0]] += value - sum(levels.values())
        for a, b in zip(order, order[1:]):
            if new[a] < 0:
                new[a], new[b] = 0, new[b] + new[a]
        return new

    def push_stock(self, link: Link, items: list[Push]) -> list[Pushed]:
        raise NotImplementedError

    def push_price(self, link: Link, items: list[Push]) -> list[Pushed]:
        raise NotImplementedError

    def pull_warehouse(self, link: Link, page: Optional[str]) -> Page:
        """(SKU there, units ready to sell) in the marketplace's own warehouse. For adapters with the step "warehouse"."""
        raise NotImplementedError

    def settlement_reports(self, link: Link) -> list[str]:
        """Ids of the finished settlement reports. For adapters with the step "settlements"."""
        raise NotImplementedError

    def settlement_report(self, link: Link, ref: str) -> bytes:
        raise NotImplementedError

    def fee_estimates(self, link: Link, items: list[Push]) -> dict[str, float]:
        """Item id -> commission % at the given price, by the marketplace's own estimate. For the step "fees"."""
        raise NotImplementedError

    def verify_event(self, headers: Mapping[str, str], body: bytes) -> Optional[Event]:
        """The event, or None when the signature isn't the channel's."""
        return None

    def disconnect(self, link: Link) -> None:
        """Give the access back, where the channel has a way to do that."""


# ------------------------------------------------------------------ helpers

def paise(value: Any) -> Optional[int]:
    """A channel's rupee amount as whole paise."""
    if value is None or value == "":
        return None
    try:
        return int((Decimal(str(value)) * 100).quantize(Decimal(1)))
    except (InvalidOperation, ValueError):
        return None


def rupees(amount: int) -> str:
    return f"{Decimal(amount) / 100:.2f}"


def when(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    if len(text) > 5 and text[-5] in "+-" and text[-3] != ":":  # +0530
        text = f"{text[:-2]}:{text[-2:]}"
    try:
        t = datetime.fromisoformat(text)
    except ValueError:
        try:  # Python 3.9 reads only 3 or 6 decimals
            t = datetime.strptime(text[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def soon(seconds: Any) -> Optional[datetime]:
    try:
        return datetime.now(timezone.utc) + timedelta(seconds=int(seconds)) if seconds is not None else None
    except (TypeError, ValueError):
        return None


def call(name: str, method: str, url: str, *, link: Optional[Link] = None, waits: int = 2, **kw) -> httpx.Response:
    """One request to a channel. Short waits are sat out here; a longer one ends the sync until later."""
    for attempt in range(waits + 1):
        try:
            with httpx.Client(timeout=TIMEOUT, transport=transport, follow_redirects=False) as client:
                r = client.request(method, url, **kw)
        except httpx.HTTPError:  # its text can hold the address, and an address can hold a code
            raise TryLater(f"{name} didn't answer. EcomMind will try again.", 120) from None
        if r.status_code == 429:
            wait = _wait(r)
            if attempt < waits and wait <= 4 and (link is None or link.left() > wait + 5):
                time.sleep(wait)
                continue
            raise TryLater(f"{name} asked EcomMind to slow down. It carries on shortly.", max(wait, 60))
        if r.status_code >= 500:
            raise TryLater(f"{name} has a problem on its side. EcomMind will try again.", 300)
        return r
    raise TryLater(f"{name} asked EcomMind to slow down. It carries on shortly.", 60)


def _wait(r: httpx.Response) -> float:
    """How long to wait, from what the channel says: seconds, or Amazon's calls per second."""
    try:
        if r.headers.get("retry-after"):
            return max(0.0, float(r.headers["retry-after"]))
        rate = float(r.headers.get("x-amzn-ratelimit-limit") or 0)
        return 1 / rate if rate > 0 else 2.0
    except ValueError:
        return 2.0


def answer(name: str, r: httpx.Response) -> Any:
    try:
        return r.json()
    except ValueError:
        raise TryLater(f"{name} sent an answer EcomMind couldn't read. It will try again.", 300) from None
