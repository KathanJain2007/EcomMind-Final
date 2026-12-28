"""A pretend Shiprocket with a wallet. Shapes are from apidocs.shiprocket.in; nothing here reaches Shiprocket."""
import json
from datetime import datetime, timedelta, timezone

import httpx

EMAIL, PASSWORD = "api@shop.in", "s3cret-sr-pass"
IST = timezone(timedelta(hours=5, minutes=30))
PREFIX = "/v1/external"


class FakeShiprocket:
    def __init__(self):
        self.wallet, self.orders, self.shipments, self.log = 1000.0, {}, {}, []
        self.couriers = [
            {"courier_company_id": 10, "courier_name": "Delhivery Surface", "rate": 62.3, "estimated_delivery_days": "4", "etd": "Jan 02, 2027", "rating": 4.4, "charge_weight": 0.5, "rto_charges": 55, "blocked": 0},
            {"courier_company_id": 24, "courier_name": "Xpressbees Air", "rate": 88, "estimated_delivery_days": "2", "etd": "Dec 31, 2026", "rating": 4.1, "charge_weight": 0.5, "rto_charges": 80, "blocked": 0},
            {"courier_company_id": 33, "courier_name": "No Price Express", "rate": "N/A", "estimated_delivery_days": "1", "blocked": 0},
        ]
        self.password, self.tokens, self.signins = PASSWORD, set(), 0
        self.fail = {}  # path -> list of what to do instead: an exception, a response, or "after" (do it, then lose the answer)
        self.auto_assign = False
        self.hook = {"is_active": False, "url": "", "x-api-key": ""}
        self.on_save = None  # calls the site the way Shiprocket tests a new webhook address
        self.refuse_cancel = None

    # ------------------------------------------------- requests
    def __call__(self, r: httpx.Request) -> httpx.Response:
        assert r.url.host == "apiv2.shiprocket.in" and r.url.path.startswith(PREFIX), r.url
        path = r.url.path[len(PREFIX):]
        body = json.loads(r.content) if r.content else {}
        self.log.append((r.method, path, body, dict(r.url.params)))
        if path == "/auth/login":
            self.signins += 1
            if (body["email"], body["password"]) != (EMAIL, self.password):
                return httpx.Response(400, json={"message": "Invalid email and password combination", "status_code": 400})
            token = f"sr-token-{self.signins}"
            self.tokens.add(token)
            return httpx.Response(200, json={"token": token, "company_id": 7, "email": body["email"]})
        if r.headers.get("authorization", "")[7:] not in self.tokens:
            return httpx.Response(401, json={"message": "Token has expired", "status_code": 401})
        planned = self.fail.get(path) or []
        plan = planned.pop(0) if planned else None
        if isinstance(plan, Exception):
            raise plan
        if isinstance(plan, httpx.Response):
            return plan
        answer = getattr(self, "_" + next(n for p, n in (
            ("/settings/company/pickup", "pickups"), ("/account/details/wallet-balance", "balance"), ("/courier/serviceability", "rates"), ("/orders/create/adhoc", "create"),
            ("/courier/assign/awb", "assign"), ("/courier/generate/pickup", "collect"), ("/courier/generate/label", "label"), ("/courier/track/awbs", "track"),
            ("/orders/cancel/shipment/awbs", "cancel"), ("/orders/cancel", "cancel_order"), ("/shipments/", "look"), ("/settings/webhook/getWebhookUrl", "hook_now"),
            ("/settings/webhook/storeUrl", "hook_save"), ("/settings/webhook/switch", "hook_stop")) if path.startswith(p)))(body, path, r.url.params)
        if plan == "after":
            raise httpx.ReadTimeout("slow")
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    def _pickups(self, *_):
        return {"data": {"company_name": "Shop", "shipping_address": [
            {"id": 1, "pickup_location": "Godown", "city": "Pune", "state": "Maharashtra", "pin_code": "411001", "phone": "9800000000", "is_primary_location": 0},
            {"id": 2, "pickup_location": "Primary", "city": "Mumbai", "state": "Maharashtra", "pin_code": "400001", "phone": "9800000000", "is_primary_location": 1}]}}

    def _balance(self, *_): return {"data": {"balance_amount": f"{self.wallet:.2f}"}}

    def _rates(self, _b, _p, params):
        if params["delivery_postcode"] == "799999":
            return {"status": 404, "message": "No courier serviceable"}
        return {"status": 200, "data": {"recommended_courier_company_id": 24, "available_courier_companies": self.couriers}}

    def _create(self, b, *_):
        for k in ("order_id", "order_date", "pickup_location", "billing_customer_name", "billing_address", "billing_city", "billing_pincode", "billing_state", "billing_email", "billing_phone",
                  "order_items", "payment_method", "sub_total", "length", "breadth", "height", "weight"):
            assert b.get(k) not in (None, ""), k
        assert len(b["billing_phone"]) == 10 and len(b["order_id"]) <= 50
        n = next((n for n, o in self.orders.items() if o["order_id"] == b["order_id"]), None)
        if n is None:
            n = 5000 + len(self.orders)
            self.orders[n] = {**b, "cancelled": False}
            self.shipments[str(n + 4000)] = {"order": n, "awb": None, "status": None, "courier": None, "charge": 0.0, "scans": []}
            if self.auto_assign:
                self._assign({"shipment_id": str(n + 4000), "courier_id": 10}, "", {})
        return {"order_id": n, "shipment_id": n + 4000, "status": "NEW", "status_code": 1, "awb_code": self.shipments[str(n + 4000)]["awb"]}

    def _assign(self, b, *_):
        assert "status" not in b  # never "reassign"
        s = self.shipments[str(b["shipment_id"])]
        if s["awb"]:
            return httpx.Response(400, json={"message": f"AWB is already assigned with awb - {s['awb']} and status - 1", "status_code": 400})
        c = next(c for c in self.couriers if c["courier_company_id"] == b["courier_id"])
        if self.wallet < c["rate"]:
            return {"awb_assign_status": 0, "status_code": 350, "message": "Please recharge your ShipRocket wallet."}
        self.wallet = round(self.wallet - c["rate"], 2)
        s.update(awb=f"AWB{b['shipment_id']}", status=1, courier=c["courier_name"], charge=c["rate"])
        return {"awb_assign_status": 1, "response": {"data": {"awb_code": s["awb"], "courier_company_id": b["courier_id"], "courier_name": c["courier_name"], "freight_charges": c["rate"]}}}

    def _look(self, _b, path, _q):
        s = self.shipments[path.rsplit("/", 1)[-1]]
        return {"data": {"id": 1, "awb": s["awb"], "courier": s["courier"], "status": s["status"],
                         "charges": {"applied_weight_amount": f"{s['charge']:.2f}", "charged_weight_amount": f"{s['charge']:.2f}" if s.get("weighed") else "N/A", "freight_charges": "-"}}}

    def _collect(self, b, *_):
        s = self.shipments[str(b["shipment_id"][0])]
        if s["status"] and s["status"] >= 3:
            return httpx.Response(400, json={"message": "Already in Pickup Queue."})
        s["status"] = 3
        return {"pickup_status": 1, "response": {"pickup_scheduled_date": "2026-12-29 11:00:00", "pickup_token_number": "T1"}}

    def _label(self, b, *_):
        return {"label_created": 1, "label_url": "https://bucket.s3.amazonaws.com/labels.pdf", "not_created": [int(i) for i in b["shipment_id"] if not self.shipments[str(i)]["awb"]]}

    def _cancel(self, b, *_):
        if self.refuse_cancel:
            return {"message": self.refuse_cancel}
        for s in self.shipments.values():
            if s["awb"] in b["awbs"] and s["status"] != 8:
                s["status"], self.wallet = 8, round(self.wallet + s["charge"], 2)
        return httpx.Response(204)

    def _cancel_order(self, b, *_):
        for i in b["ids"]:
            self.orders[i]["cancelled"] = True
        return {"message": "Order cancelled successfully.", "status_code": 200}

    def _track(self, b, *_):
        assert len(b["awbs"]) <= 50
        out = {}
        for s in self.shipments.values():
            if s["awb"] in b["awbs"]:
                out[s["awb"]] = {"tracking_data": {"track_status": 1, "shipment_status": s["status"], "track_url": f"https://app.shiprocket.in/tracking/awb/{s['awb']}",
                                                   "shipment_track": [{"awb_code": s["awb"], "current_status": "Moving"}], "shipment_track_activities": s["scans"][::-1]}}
        return out or {"tracking_data": {"track_status": 0, "error": "There is no shipment"}}

    def _hook_now(self, *_): return {"status": True, "data": self.hook}

    def _hook_save(self, b, *_):
        if self.on_save and self.on_save(b["key"]) != 200:
            return {"status": False, "message": "failed"}
        self.hook = {"is_active": True, "url": b["url"], "x-api-key": b["key"]}
        return {"status": True, "message": "Endpoint saved successfully."}

    def _hook_stop(self, *_):
        self.hook["is_active"] = False
        return {"status": True, "data": {"is_active": False}}

    # ------------------------------------------------- what happens on the road
    def scan(self, awb, status, at, activity="", label=""):
        s = next(s for s in self.shipments.values() if s["awb"] == awb)
        s["status"] = status
        s["scans"].append({"date": at.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S"), "activity": activity or f"Status {status}", "location": "Pune", "sr-status": str(status),
                           "sr-status-label": label or f"STATUS {status}"})

    def asked(self, path): return [x for x in self.log if x[1].startswith(path)]
