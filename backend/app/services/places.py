"""
Verifies a Google Maps place chosen in the browser and returns its address
as Google knows it.

The browser only ever sends us a `place_id` (from Places Autocomplete). We
then ask Google for that place's details ourselves, server-side, and store
exactly what Google returns. That is what makes the stored location
trustworthy: a client cannot submit an invented address, because the
address text never comes from the client at all, and an invented place id
is simply rejected by Google.

Uses Places API (New) — Place Details:
https://developers.google.com/maps/documentation/places/web-service/place-details
"""
import logging
import re
from dataclasses import dataclass
from urllib.parse import quote, urlencode

import httpx

from app.config import get_settings

logger = logging.getLogger("flagfix.places")

_PLACE_DETAILS_URL = "https://places.googleapis.com/v1/places/{place_id}"

# Only what we store. The field mask also decides what Google bills for, so
# nothing is requested "just in case".
_FIELD_MASK = "id,displayName,formattedAddress,addressComponents,location,googleMapsUri"

# Google place ids are URL-safe base64-ish tokens. Checking the shape before
# putting one into a URL path keeps "../" or query tricks out of the request.
PLACE_ID_PATTERN = r"^[A-Za-z0-9_-]{10,300}$"
_PLACE_ID_RE = re.compile(PLACE_ID_PATTERN)


class PlacesNotConfigured(Exception):
    """GOOGLE_MAPS_SERVER_API_KEY is not set."""


class PlaceNotFound(Exception):
    """Google does not recognise this place id (invalid or fabricated)."""


class PlacesUnavailable(Exception):
    """Google could not be reached, or refused the request (bad key, quota)."""


@dataclass(frozen=True)
class VerifiedPlace:
    place_id: str
    name: str | None
    formatted_address: str
    city: str | None
    state: str | None
    postal_code: str | None
    latitude: float | None
    longitude: float | None
    google_maps_url: str


def _component(components: list[dict], *types: str) -> str | None:
    """First component matching any of `types`, in the order given."""
    for wanted in types:
        for comp in components:
            if wanted in (comp.get("types") or []):
                text = (comp.get("longText") or comp.get("shortText") or "").strip()
                if text:
                    return text
    return None


def _maps_url(place_id: str, name: str | None, fallback: str) -> str:
    """Google's documented, stable "open this place" URL format."""
    query = urlencode({"api": "1", "query": name or fallback, "query_place_id": place_id}, quote_via=quote)
    return f"https://www.google.com/maps/search/?{query}"


def parse_place(data: dict) -> VerifiedPlace:
    place_id = data.get("id")
    formatted = (data.get("formattedAddress") or "").strip()
    if not place_id or not formatted:
        # A place with no address (rare: some area-level results) cannot
        # serve as an institution's address.
        raise PlaceNotFound("Google returned no address for this place.")

    components = data.get("addressComponents") or []
    location = data.get("location") or {}
    name = ((data.get("displayName") or {}).get("text") or "").strip() or None

    lat = location.get("latitude")
    lng = location.get("longitude")

    maps_url = data.get("googleMapsUri") or ""
    if not maps_url.startswith("https://"):
        maps_url = _maps_url(place_id, name, formatted)

    return VerifiedPlace(
        place_id=place_id,
        name=name,
        formatted_address=formatted,
        # Indian addresses: the city is usually `locality`; some places only
        # carry the district (`administrative_area_level_3`/`_2`).
        city=_component(
            components, "locality", "postal_town", "administrative_area_level_3", "administrative_area_level_2"
        ),
        state=_component(components, "administrative_area_level_1"),
        postal_code=_component(components, "postal_code"),
        latitude=float(lat) if isinstance(lat, (int, float)) else None,
        longitude=float(lng) if isinstance(lng, (int, float)) else None,
        google_maps_url=maps_url,
    )


async def verify_place(
    place_id: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> VerifiedPlace:
    """Look `place_id` up on Google and return its verified address.

    (The browser's Autocomplete session is closed in the browser itself,
    when it fetches the picked place's address to show the user; the Maps
    JS API keeps that session token opaque, so it cannot be sent here.)
    """
    key = get_settings().google_maps_server_api_key
    if not key:
        raise PlacesNotConfigured()
    if not _PLACE_ID_RE.match(place_id or ""):
        raise PlaceNotFound("That is not a valid Google Maps place.")

    params = {"languageCode": "en"}

    try:
        async with httpx.AsyncClient(timeout=8.0, transport=transport) as client:
            response = await client.get(
                _PLACE_DETAILS_URL.format(place_id=place_id),
                params=params,
                headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": _FIELD_MASK},
            )
    except httpx.HTTPError as exc:
        logger.warning("Google Places request failed: %s", exc)
        raise PlacesUnavailable() from exc

    if response.status_code in (400, 404):
        # Google answers an unknown or malformed id with 404 / INVALID_ARGUMENT.
        raise PlaceNotFound("Google Maps does not recognise that place.")
    if response.status_code != 200:
        # 403 (key restricted / API not enabled), 429 (quota) and 5xx are our
        # configuration or Google's outage, never the user's fault.
        logger.error("Google Places returned %s: %s", response.status_code, response.text[:500])
        raise PlacesUnavailable()

    try:
        return parse_place(response.json())
    except ValueError as exc:  # malformed JSON
        raise PlacesUnavailable() from exc
