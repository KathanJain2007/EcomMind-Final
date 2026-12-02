"""Security hardening: zip-bomb uploads, place IDs that could steer the Google request, CSV formula injection."""
import io
import zipfile


def _zip_bomb() -> bytes:
    """A tiny .xlsx whose one part declares ~110 MB once unzipped."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        with z.open("xl/worksheets/sheet1.xml", "w") as part:
            chunk = b"0" * (1024 * 1024)
            for _ in range(110):
                part.write(chunk)
    return buf.getvalue()


def test_excel_zip_bomb_is_refused_before_it_is_opened(seller):
    bomb = _zip_bomb()
    assert len(bomb) < 1024 * 1024  # under the 10 MB upload limit by far
    r = seller.post("/api/imports", files={"file": ("Products.xlsx", bomb, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 413 and r.json()["error"]["code"] == "file_too_large"


def test_a_file_that_is_not_really_xlsx_is_refused(seller):
    r = seller.post("/api/imports", files={"file": ("Products.xlsx", b"not a zip at all", "application/octet-stream")})
    assert r.status_code == 422 and r.json()["error"]["code"] == "unreadable_file"


def test_place_ids_cannot_change_the_google_path(monkeypatch):
    # Called directly: an HTTP client would resolve ".." itself before the request is sent.
    import pytest
    from app.config import settings
    from app.errors import ApiError
    from app.services import places
    monkeypatch.setattr(settings, "google_maps_api_key", "test-key")

    def no_network(*_a, **_k):
        raise AssertionError("an invalid place id must be refused before any request to Google")

    monkeypatch.setattr(places, "_request", no_network)
    for bad in ("..", "../..", "%2E%2E", "a.b", "abc def", "x" * 301):
        with pytest.raises(ApiError) as e:
            places.details(bad, None)
        assert e.value.status == 422, bad


def test_csv_exports_neutralise_spreadsheet_formulas(seller):
    r = seller.post("/api/activity/events", json={"agent": "Pricing Agent", "action": '=HYPERLINK("http://evil.test","Click")',
                                                  "status": "info"})
    assert r.status_code == 201, r.text
    csv_text = seller.get("/api/activity/events.csv?days=365").text
    assert "'=HYPERLINK" in csv_text
    assert '\n=HYPERLINK' not in csv_text and ',=HYPERLINK' not in csv_text and ',"=HYPERLINK' not in csv_text


def test_negative_amounts_in_csv_exports_stay_numbers():
    from app.routers.activity import _cell
    assert _cell("-12.00") == "-12.00" and _cell(-5) == -5
    assert _cell("-cmd") == "'-cmd" and _cell("@SUM(A1)") == "'@SUM(A1)" and _cell("plain") == "plain"
