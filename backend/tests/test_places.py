"""
Google Maps place verification (services/places.py) and the request-level
rules around it. No database and no real network: Google is replaced by an
httpx MockTransport, so these run anywhere.
"""
import uuid

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import app
from app.security import create_access_token
from app.services import places
from app.services.places import (
    PlaceNotFound,
    PlacesNotConfigured,
    PlacesUnavailable,
    parse_place,
    verify_place,
)

GOOD_ID = "ChIJL_P_CXMEDTkRw0ZdG-0GVvw"

# Trimmed from a real Places API (New) Place Details response.
GOOGLE_PLACE = {
    "id": GOOD_ID,
    "displayName": {"text": "Indian School of Business", "languageCode": "en"},
    "formattedAddress": "Gachibowli, Hyderabad, Telangana 500111, India",
    "addressComponents": [
        {"longText": "Gachibowli", "shortText": "Gachibowli", "types": ["sublocality_level_1", "sublocality", "political"]},
        {"longText": "Hyderabad", "shortText": "Hyderabad", "types": ["locality", "political"]},
        {"longText": "Rangareddy", "shortText": "Rangareddy", "types": ["administrative_area_level_3", "political"]},
        {"longText": "Telangana", "shortText": "TS", "types": ["administrative_area_level_1", "political"]},
        {"longText": "India", "shortText": "IN", "types": ["country", "political"]},
        {"longText": "500111", "shortText": "500111", "types": ["postal_code"]},
    ],
    "location": {"latitude": 17.4335, "longitude": 78.3010},
    "googleMapsUri": "https://maps.google.com/?cid=1234567890",
}


@pytest.fixture
def server_key(monkeypatch):
    settings = Settings(
        database_url="postgresql+asyncpg://u:p@localhost/db",
        jwt_secret_key="k",
        google_maps_server_api_key="server-key",
    )
    monkeypatch.setattr(places, "get_settings", lambda: settings)


def _google(status_code: int, body: dict | None = None, seen: list | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status_code, json=body or {})

    return httpx.MockTransport(handler)


# --- parsing -----------------------------------------------------------------

def test_parse_extracts_every_address_part():
    place = parse_place(GOOGLE_PLACE)
    assert place.place_id == GOOD_ID
    assert place.name == "Indian School of Business"
    assert place.formatted_address.startswith("Gachibowli, Hyderabad")
    assert place.city == "Hyderabad"
    assert place.state == "Telangana"  # the long name, not "TS"
    assert place.postal_code == "500111"
    assert (place.latitude, place.longitude) == (17.4335, 78.3010)
    assert place.google_maps_url == "https://maps.google.com/?cid=1234567890"


def test_parse_builds_a_maps_link_when_google_gives_none():
    data = {**GOOGLE_PLACE}
    data.pop("googleMapsUri")
    url = parse_place(data).google_maps_url
    assert url.startswith("https://www.google.com/maps/search/?api=1&")
    assert f"query_place_id={GOOD_ID}" in url


def test_parse_falls_back_to_district_when_there_is_no_locality():
    data = {
        **GOOGLE_PLACE,
        "addressComponents": [
            c for c in GOOGLE_PLACE["addressComponents"] if "locality" not in c["types"]
        ],
    }
    assert parse_place(data).city == "Rangareddy"


def test_a_place_without_an_address_is_rejected():
    with pytest.raises(PlaceNotFound):
        parse_place({"id": GOOD_ID, "displayName": {"text": "Somewhere"}})


# --- talking to Google ---------------------------------------------------------

@pytest.mark.asyncio
async def test_verify_sends_key_and_field_mask(server_key):
    seen: list[httpx.Request] = []
    place = await verify_place(GOOD_ID, transport=_google(200, GOOGLE_PLACE, seen))

    assert place.city == "Hyderabad"
    request = seen[0]
    assert request.url.path == f"/v1/places/{GOOD_ID}"
    assert request.headers["X-Goog-Api-Key"] == "server-key"
    assert "formattedAddress" in request.headers["X-Goog-FieldMask"]
    assert request.url.params["languageCode"] == "en"


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [400, 404])
async def test_unknown_place_is_not_found(server_key, code):
    with pytest.raises(PlaceNotFound):
        await verify_place(GOOD_ID, transport=_google(code))


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [403, 429, 500])
async def test_google_side_failures_are_unavailable_not_the_users_fault(server_key, code):
    with pytest.raises(PlacesUnavailable):
        await verify_place(GOOD_ID, transport=_google(code))


@pytest.mark.asyncio
async def test_network_error_is_unavailable(server_key):
    def boom(request):
        raise httpx.ConnectError("down")

    with pytest.raises(PlacesUnavailable):
        await verify_place(GOOD_ID, transport=httpx.MockTransport(boom))


@pytest.mark.asyncio
async def test_malformed_place_id_never_reaches_google(server_key):
    seen: list = []
    with pytest.raises(PlaceNotFound):
        await verify_place("../../v1/other?x=", transport=_google(200, GOOGLE_PLACE, seen))
    assert seen == []


@pytest.mark.asyncio
async def test_missing_server_key_is_reported(monkeypatch):
    settings = Settings(database_url="postgresql+asyncpg://u:p@localhost/db", jwt_secret_key="k")
    monkeypatch.setattr(places, "get_settings", lambda: settings)
    with pytest.raises(PlacesNotConfigured):
        await verify_place(GOOD_ID)


# --- request validation (rejected before any database or Google call) --------

def _org_body(**overrides):
    body = {
        "org_name": "Test Institution",
        "org_slug": f"t-{uuid.uuid4().hex[:8]}",
        "org_type": "university",
        "owner_name": "Owner",
        "owner_email": "owner@example.com",
        "owner_password": "password123",
        "place": {"place_id": GOOD_ID},
    }
    body.update(overrides)
    return body


async def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_creating_an_institution_without_a_place_is_rejected():
    body = _org_body()
    body.pop("place")
    # A typed address alone is no longer accepted in its place.
    body.update(address="Gachibowli", city="Hyderabad", state="Telangana")
    async with await _client() as client:
        response = await client.post("/api/orgs", json=body)
    assert response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["", "short", "has spaces in it ok", "../../etc/passwd"])
async def test_a_place_id_that_is_not_a_google_id_is_rejected(bad):
    async with await _client() as client:
        response = await client.post("/api/orgs", json=_org_body(place={"place_id": bad}))
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_changing_the_location_needs_a_login():
    async with await _client() as client:
        response = await client.patch("/api/orgs/me", json={"place": {"place_id": GOOD_ID}})
    assert response.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["admin", "resolver", "reporter"])
async def test_only_the_owner_can_change_the_location(role):
    token = create_access_token(user_id=uuid.uuid4(), org_id=uuid.uuid4(), role=role)
    async with await _client() as client:
        response = await client.patch(
            "/api/orgs/me",
            json={"place": {"place_id": GOOD_ID}},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 403


# --- the location on every member's profile ----------------------------------

def test_profile_shows_the_location_only_once_a_place_is_picked():
    from app.api.auth import _org_location
    from app.models.tenancy import Organization

    legacy = Organization(name="Old", slug="old", address="typed by hand")
    assert _org_location(legacy) == {}, "a typed address is not a verified location"

    picked = Organization(
        name="New",
        slug="new",
        address="Gachibowli, Hyderabad, Telangana 500111, India",
        google_place_id=GOOD_ID,
        place_name="Indian School of Business",
        google_maps_url="https://maps.google.com/?cid=1",
    )
    assert _org_location(picked) == {
        "org_place_name": "Indian School of Business",
        "org_address": "Gachibowli, Hyderabad, Telangana 500111, India",
        "org_maps_url": "https://maps.google.com/?cid=1",
    }
