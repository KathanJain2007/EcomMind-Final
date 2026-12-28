"""Looking a seller's GSTIN up on GST records. The lookup service here is a pretend one."""
import httpx
import pytest

from app import db as dbmod
from app.config import settings
from app.integrations.channels import base
from app.models import ActivityEvent, Business
from app.services import gst_check
from conftest import VALID_GSTIN, register
from test_gstin_business import onboard

OTHER = "29AAGCB7383J1Z4"


class Records:
    """gstinapi.in, as its documentation describes it."""

    def __init__(self):
        self.code, self.asked, self.before = 200, [], None
        self.data = {"legal_name": "ASHA RAO", "trade_name": "ASHA STORE", "status": "Active", "taxpayer_type": "Regular", "address": "12 MG Road"}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "www.gstinapi.in" and request.headers["x-api-key"] == "gak_secret"
        gstin = request.url.path.rsplit("/", 1)[1]
        self.asked.append(gstin)
        if self.before:
            self.before()
        if self.code != 200:
            return httpx.Response(self.code, json={"success": False, "error": "refused"})
        return httpx.Response(200, json={"success": True, "gstin": gstin, "data": {"gstin": gstin, **self.data}})


@pytest.fixture()
def records(monkeypatch):
    r = Records()
    monkeypatch.setattr(settings, "gst_check_key", "gak_secret")
    monkeypatch.setattr(base, "transport", httpx.MockTransport(r))
    return r


@pytest.fixture()
def seller(client, records):
    register(client)
    assert onboard(client).status_code == 200
    return client


def check(client):
    return client.post("/api/business/gstin/check")


def confirm(client, gstin=VALID_GSTIN):
    return client.post("/api/business/gstin/confirm", json={"gstin": gstin})


def error(r):
    return r.status_code, r.json()["error"]["code"]


def test_active_number_shows_the_registered_name_then_the_seller_confirms(seller, records):
    r = check(seller)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["gstinStatus"] == "active" and p["gstinNote"] == "Found active on GST records."
    g = p["gstCheck"]
    assert (g["legalName"], g["tradeName"], g["taxpayerType"], g["nameMatches"], g["confirmedAt"]) == ("ASHA RAO", "ASHA STORE", "Regular", True, None)
    assert g["checkedAt"] and records.asked == [VALID_GSTIN]
    assert confirm(seller).json()["gstCheck"]["confirmedAt"]
    with dbmod.SessionLocal() as db:
        assert db.query(ActivityEvent).filter(ActivityEvent.agent == "GST check").count() == 1


@pytest.mark.parametrize("status", ["Cancelled", "Suspended", "Inactive", "Something new"])
def test_anything_but_active_is_said_plainly_and_cannot_be_confirmed(seller, records, status):
    records.data["status"] = status
    p = check(seller).json()
    assert p["gstinStatus"] == "inactive" and status in p["gstinNote"]
    assert error(confirm(seller)) == (409, "gstin_not_active")


def test_a_number_nobody_holds(seller, records):
    records.code = 404
    p = check(seller).json()
    assert p["gstinStatus"] == "not_found" and "no such GSTIN" in p["gstinNote"] and p["gstCheck"]["legalName"] is None
    assert error(confirm(seller)) == (409, "gstin_not_active")


@pytest.mark.parametrize("code, words", [(503, "Try again"), (502, "Try again"), (429, "Try again"), (401, "on our side"), (402, "on our side"), (403, "on our side")])
def test_no_answer_never_changes_what_we_know(seller, records, code, words):
    check(seller)
    confirm(seller)
    records.code = code
    r = check(seller)
    assert error(r) == (502, "gst_check_failed") and words in r.json()["error"]["message"]
    p = seller.get("/api/business/profile").json()
    assert p["gstinStatus"] == "active" and p["gstCheck"]["confirmedAt"]


@pytest.mark.parametrize("answer", [
    httpx.Response(404, text="<h1>Not found</h1>"), httpx.Response(200, text="hello"), httpx.Response(200, json=[]),
    httpx.Response(200, json={"success": True, "data": None}), httpx.Response(200, json={"success": False}),
    httpx.Response(200, json={"success": True, "data": {"gstin": OTHER, "status": "Active", "legal_name": "SOMEONE ELSE"}}),
])
def test_an_answer_that_makes_no_sense_is_not_believed(seller, monkeypatch, answer):
    monkeypatch.setattr(base, "transport", httpx.MockTransport(lambda _: answer))
    assert error(check(seller)) == (502, "gst_check_failed")
    assert seller.get("/api/business/profile").json()["gstinStatus"] == "format_validated"


def test_a_lost_connection_is_not_an_answer(seller, monkeypatch):
    def drop(request):
        raise httpx.ReadTimeout("slow", request=request)
    monkeypatch.setattr(base, "transport", httpx.MockTransport(drop))
    assert error(check(seller)) == (502, "gst_check_failed")


def test_a_new_number_starts_again_and_the_same_one_does_not(seller):
    check(seller)
    confirm(seller)
    same = seller.patch("/api/business/profile", json={"gstin": VALID_GSTIN.lower()}).json()
    assert same["gstinStatus"] == "active" and same["gstCheck"]["confirmedAt"]
    new = seller.patch("/api/business/profile", json={"gstin": OTHER}).json()
    assert new["gstinStatus"] == "format_validated" and "hasn't checked" in new["gstinNote"]
    assert not any(new["gstCheck"][k] for k in ("checkedAt", "legalName", "tradeName", "taxpayerType", "recordStatus", "confirmedAt"))
    assert error(confirm(seller)) == (409, "gstin_not_active")


def test_a_number_changed_during_the_check_keeps_its_own_state(seller, records):
    records.before = lambda: seller.patch("/api/business/profile", json={"gstin": OTHER})
    assert error(check(seller)) == (409, "gstin_changed")
    p = seller.get("/api/business/profile").json()
    assert p["gstin"] == OTHER and p["gstinStatus"] == "format_validated"


def test_checking_again_keeps_the_confirmation_only_for_the_same_holder(seller, records):
    check(seller)
    confirm(seller)
    assert check(seller).json()["gstCheck"]["confirmedAt"]
    records.data["legal_name"] = "NEW OWNER"
    assert check(seller).json()["gstCheck"]["confirmedAt"] is None


def test_paid_checks_are_limited_for_each_business_and_for_the_site(seller, records, monkeypatch):
    for _ in range(gst_check.PER_BUSINESS):
        assert check(seller).status_code == 200
    assert error(check(seller)) == (429, "too_many_gst_checks")
    seller.post("/api/auth/logout")
    register(seller, email="second.seller@gmail.com")
    onboard(seller, gstin=OTHER)
    assert check(seller).status_code == 200  # another business has its own allowance ...
    monkeypatch.setattr(gst_check, "PER_SITE", gst_check.PER_BUSINESS + 1)
    assert error(check(seller)) == (429, "gst_checks_busy")  # ... inside the site's
    assert len(records.asked) == gst_check.PER_BUSINESS + 1


def test_off_without_a_key_missing_number_and_demo(client, records, monkeypatch):
    assert client.post("/api/auth/demo").status_code == 200
    assert error(check(client)) == (403, "demo_account")
    client.post("/api/auth/logout")
    register(client)
    assert error(check(client)) == (409, "gstin_missing")
    onboard(client)
    monkeypatch.setattr(settings, "gst_check_key", "")
    assert error(check(client)) == (503, "gst_check_off")
    assert client.get("/api/business/profile").json()["gstCheck"]["available"] is False
    assert records.asked == []


def test_one_seller_never_sees_or_confirms_anothers_registration(seller):
    check(seller)
    seller.post("/api/auth/logout")
    assert check(seller).status_code == 401 and confirm(seller).status_code == 401
    register(seller, email="second.seller@gmail.com")
    assert "ASHA RAO" not in seller.get("/api/business/profile").text
    assert error(confirm(seller)) == (409, "gstin_not_active")
    with dbmod.SessionLocal() as db:
        assert db.query(Business).filter(Business.gst_confirmed_at.is_not(None)).count() == 0


def test_the_key_and_the_number_stay_out_of_the_log(seller, records, caplog):
    records.code = 402
    r = check(seller)
    assert "gak_secret" not in caplog.text + r.text and VALID_GSTIN not in caplog.text


@pytest.mark.parametrize("ours, legal, trade, same", [
    ("Asha Store", "ASHA RAO", "ASHA STORE", True),
    ("Kala Crafts", "KALA CRAFTS PRIVATE LIMITED", None, True),
    ("Kala Crafts Pvt. Ltd.", "Kala Crafts", None, True),
    ("Kala Crafts", "MEHTA TRADERS", "MEHTA TRADERS", False),
    ("The Company", "ANYTHING LTD", None, False),  # nothing left to compare
    ("कला स्टोर", "कला स्टोर", None, True),
])
def test_name_hint(ours, legal, trade, same):
    assert gst_check.same_name(ours, legal, trade) is same
