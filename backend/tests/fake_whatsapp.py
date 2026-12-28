"""A pretend WhatsApp. Shapes are from Meta's documentation; nothing here reaches Meta."""
import hashlib
import hmac
import itertools
import json
from datetime import datetime, timedelta, timezone

import httpx

from app import db as dbmod
from app.config import settings
from app.integrations.channels import base
from app.services import whatsapp as svc

SECRET, NUMBER_ID, CUSTOMER = "app-secret", "106540352242922", "98200 12345"
IST = timezone(timedelta(hours=5, minutes=30))


class Clock:
    """Noon in India today, until a test moves it."""
    def __init__(self):
        self.now = datetime.now(IST).replace(hour=12, minute=0, second=0, microsecond=0).astimezone(timezone.utc)

    def __call__(self): return self.now
    def forward(self, **kw): self.now += timedelta(**kw)
    def at(self, hour): self.now = self.now.astimezone(IST).replace(hour=hour).astimezone(timezone.utc)


class FakeWhatsApp:
    def __init__(self, clock):
        self.sent, self.queue, self.ids, self.clock, self.other = [], [], itertools.count(1), clock, None

    def __call__(self, r: httpx.Request) -> httpx.Response:
        if r.url.host != "graph.facebook.com":
            return self.other(r)
        assert r.url.path == f"/v27.0/{NUMBER_ID}/messages" and r.headers["authorization"] == "Bearer wa-token"
        body = json.loads(r.content)
        if self.queue:
            answer = self.queue.pop(0)
            if isinstance(answer, Exception):
                raise answer
            if isinstance(answer, int):
                return httpx.Response(400, json={"error": {"message": f"(#{answer}) about {body['to']}", "code": answer}})
            return answer
        body["wamid"] = f"wamid.{next(self.ids)}"
        self.sent.append(body)
        return httpx.Response(200, json={"messaging_product": "whatsapp", "contacts": [{"input": body["to"], "wa_id": body["to"]}],
                                         "messages": [{"id": body["wamid"], "message_status": "accepted"}]})

    # ------------------------------------------------- what Meta calls us about
    def post(self, client, value, secret=SECRET, number_id=NUMBER_ID):
        body = json.dumps({"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp", "metadata": {"display_phone_number": "15550783881", "phone_number_id": number_id}, **value}}]}]}).encode()
        sign = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return client.post("/api/whatsapp/events", content=body, headers={"x-hub-signature-256": sign}).status_code

    def tap(self, client, answer, message=None, hidden=False, **kw):
        """The customer taps a button. With ``hidden`` they use a username and their number isn't given."""
        m = message or self.sent[-1]
        payload = m["template"]["components"][1 if answer == "confirm" else 2]["parameters"][0]["payload"]
        who = {} if hidden else {"from": m["to"]}
        self.clock.forward(seconds=5)
        return self.post(client, {"messages": [{"context": {"id": m["wamid"]}, **who, "from_user_id": "IN.1", "id": "wamid.in", "type": "button",
                                                "timestamp": str(int(self.clock().timestamp())), "button": {"payload": payload, "text": "x"}}]}, **kw)

    def report(self, client, status, message=None, code=None, category="utility"):
        m = message or self.sent[-1]
        s = {"id": m["wamid"], "status": status, "timestamp": "1750030073", "recipient_id": m["to"], "recipient_user_id": "IN.1",
             "biz_opaque_callback_data": m["biz_opaque_callback_data"]}
        s.update({"errors": [{"code": code, "title": "x"}]} if code else {"pricing": {"billable": True, "pricing_model": "PMP", "type": "regular", "category": category}})
        return self.post(client, {"statuses": [s]})

    def says(self, client, text, phone="919820012345", hidden=False):
        who = {"from_user_id": "IN.1"} if hidden else {"from": phone, "from_user_id": "IN.1"}
        return self.post(client, {"messages": [{**who, "id": "wamid.t", "type": "text", "timestamp": "1750030073", "text": {"body": text}}]})


def install(monkeypatch) -> FakeWhatsApp:
    clock = Clock()
    fake = FakeWhatsApp(clock)
    for k, v in {"token": "wa-token", "phone_id": NUMBER_ID, "app_secret": SECRET, "verify_token": "verify-me", "open": True}.items():
        monkeypatch.setattr(settings, f"whatsapp_{k}", v)
    fake.other = base.transport.handler
    monkeypatch.setattr(base, "transport", httpx.MockTransport(fake))
    monkeypatch.setattr(svc, "utcnow", clock)
    return fake


def run() -> dict:
    return svc.run_due(dbmod.SessionLocal)
