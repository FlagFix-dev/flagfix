"""
End-to-end tests for institution signup — the very first thing anyone does
with FlagFix, and therefore the one path that must never be broken.

These exist because it WAS broken: an optimisation batched the
organization, its owner, the owner's role and the seeded categories into a
single flush. SQLAlchemy orders inserts within a flush from the dependency
graph it derives from relationship() declarations, and Organization has no
relationship to ProblemCategory — only a ForeignKey column, which that
graph doesn't see. So the category inserts were emitted first and the
database rejected them with a foreign-key violation, returning a 500 for
every attempt to create an institution.

The lesson encoded here: assert on the RESPONSE and on what actually
landed in the database, never just on timing. The change that broke this
was "verified" with a timing measurement that discarded the status code.

Runs against a real Postgres (same requirement as
test_similarity_clustering.py).
"""
import uuid

import dataclasses

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.api import orgs as orgs_api
from app.db import AsyncSessionLocal
from app.main import app
from app.models.catalog import ProblemCategory
from app.models.enums import LocationType
from app.models.tenancy import Location, Organization, User, UserOrgRole
from app.services.places import PlaceNotFound, VerifiedPlace

# What the (faked) Google lookup returns. The real call is covered by
# tests/test_places.py; these tests are about what signup does with it.
FAKE_PLACE = VerifiedPlace(
    place_id="ChIJfakeTestPlace0001",
    name="Example Institute of Technology",
    formatted_address="12 Example Road, Gachibowli, Hyderabad, Telangana 500032, India",
    city="Hyderabad",
    state="Telangana",
    postal_code="500032",
    latitude=17.4401,
    longitude=78.3489,
    google_maps_url="https://maps.google.com/?cid=123",
)


@pytest.fixture(autouse=True)
def fake_google_places(monkeypatch):
    """Never call Google from tests. Any place id containing "unknown" is
    treated the way Google treats a fabricated id."""
    async def _verify(place_id, *, transport=None):
        if "unknown" in place_id:
            raise PlaceNotFound()
        return dataclasses.replace(FAKE_PLACE, place_id=place_id)

    monkeypatch.setattr(orgs_api, "verify_place", _verify)


def _payload(**overrides):
    unique = uuid.uuid4().hex[:8]
    body = {
        "org_name": f"Test Institution {unique}",
        "org_slug": f"test-inst-{unique}",
        "org_type": "college",
        "place": {"place_id": "ChIJfakeTestPlace0001"},
        "num_blocks": 3,
        "owner_name": "Owner Person",
        "owner_email": f"owner-{unique}@example.com",
        "owner_password": "password123",
    }
    body.update(overrides)
    return body


async def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_creating_an_organization_seeds_its_categories():
    """The regression test for the foreign-key ordering bug.

    Asserts the status code first — the broken version returned 500 here
    while still "succeeding" under a timing-only check — then confirms
    every row that signup is supposed to create actually exists.
    """
    body = _payload()

    async with await _client() as client:
        response = await client.post("/api/orgs", json=body)

    assert response.status_code == 201, f"signup failed: {response.status_code} {response.text}"
    tokens = response.json()
    assert tokens["access_token"] and tokens["refresh_token"]

    async with AsyncSessionLocal() as session:
        org = (
            await session.execute(select(Organization).where(Organization.slug == body["org_slug"]))
        ).scalar_one()

        # A staff code must be generated at creation, or staff can never
        # sign up for this institution.
        assert org.staff_code, "every new organization needs a staff code"
        # The address is Google's, not anything the client typed.
        assert org.google_place_id == "ChIJfakeTestPlace0001"
        assert org.address == FAKE_PLACE.formatted_address
        assert org.place_name == FAKE_PLACE.name
        assert (org.city, org.state, org.pincode) == ("Hyderabad", "Telangana", "500032")
        assert (org.latitude, org.longitude) == (FAKE_PLACE.latitude, FAKE_PLACE.longitude)
        assert org.google_maps_url == FAKE_PLACE.google_maps_url
        assert org.num_blocks == body["num_blocks"]

        categories = (
            await session.execute(
                select(ProblemCategory).where(ProblemCategory.org_id == org.id)
            )
        ).scalars().all()
        assert len(categories) == 8, (
            "a new institution should start with the 8 default categories — "
            f"found {len(categories)}"
        )
        # Without these the AI's category can't be matched to anything, and
        # the quick-fix/bigger-job split has no data to work from.
        assert {c.name for c in categories} >= {"IT", "Plumbing", "Other"}
        assert all(c.typical_resolution_hours is not None for c in categories)

        owner = (
            await session.execute(select(User).where(User.email == body["owner_email"]))
        ).scalar_one()
        assert owner.password_hash and owner.password_hash != body["owner_password"], (
            "the password must be stored hashed, never in plain text"
        )

        role_row = (
            await session.execute(
                select(UserOrgRole).where(
                    UserOrgRole.user_id == owner.id, UserOrgRole.org_id == org.id
                )
            )
        ).scalar_one()
        assert role_row.role.value == "owner"


@pytest.mark.asyncio
async def test_every_institution_type_can_be_created():
    """The report came in as "I can't create the PG institution", so each
    type is exercised rather than just the default one."""
    for org_type in ("school", "college", "university", "hostel", "pg"):
        async with await _client() as client:
            response = await client.post("/api/orgs", json=_payload(org_type=org_type))
        assert response.status_code == 201, (
            f"could not create a '{org_type}' institution: "
            f"{response.status_code} {response.text}"
        )


@pytest.mark.asyncio
async def test_duplicate_workspace_url_is_rejected_cleanly():
    """A taken slug must be a clear 409, not a database-level 500."""
    body = _payload()

    async with await _client() as client:
        first = await client.post("/api/orgs", json=body)
        assert first.status_code == 201

        second = await client.post(
            "/api/orgs", json=_payload(org_slug=body["org_slug"])
        )

    assert second.status_code == 409
    assert "already taken" in second.json()["detail"].lower()


@pytest.mark.asyncio
async def test_named_blocks_and_floors_are_created_during_onboarding():
    """The onboarding wizard names blocks up front, so they must exist as
    real Locations the moment signup finishes — not as a number the owner
    has to go and turn into locations by hand afterwards.

    Floors are the delicate half: a floor points at its block through the
    raw parent_location_id column, which SQLAlchemy's insert ordering
    cannot see. If the blocks are not written first this fails with a
    foreign-key violation, exactly like the original signup outage.
    """
    body = _payload(
        org_type="hostel",
        blocks=[
            {"name": "Block A", "floors": 3},
            {"name": "Block B", "floors": 2},
            {"name": "Mess", "floors": None},
        ],
    )

    async with await _client() as client:
        response = await client.post("/api/orgs", json=body)

    assert response.status_code == 201, f"signup failed: {response.status_code} {response.text}"
    data = response.json()
    assert data["blocks_created"] == 3
    # The success screen shows these back to the owner; if they are absent
    # the owner leaves without their workspace URL or staff code.
    assert data["org_slug"] == body["org_slug"]
    assert data["org_name"] == body["org_name"]
    assert data["staff_code"]

    async with AsyncSessionLocal() as session:
        org = (
            await session.execute(select(Organization).where(Organization.slug == body["org_slug"]))
        ).scalar_one()
        assert org.num_blocks == 3, "num_blocks must follow the named list, not a client-sent count"

        locations = (
            await session.execute(select(Location).where(Location.org_id == org.id))
        ).scalars().all()

        blocks = {l.name: l for l in locations if l.type == LocationType.building}
        floors = [l for l in locations if l.type == LocationType.floor]

        assert set(blocks) == {"Block A", "Block B", "Mess"}
        assert len(floors) == 5, f"3 + 2 + 0 floors expected, found {len(floors)}"

        # Every floor must hang off its own block, and carry a readable
        # path — the UI shows `path`, it never walks the tree.
        by_parent: dict[uuid.UUID, list[Location]] = {}
        for floor in floors:
            assert floor.parent_location_id is not None, "a floor with no block is unreachable in the picker"
            by_parent.setdefault(floor.parent_location_id, []).append(floor)

        assert len(by_parent[blocks["Block A"].id]) == 3
        assert len(by_parent[blocks["Block B"].id]) == 2
        assert blocks["Mess"].id not in by_parent

        assert {f.path for f in by_parent[blocks["Block B"].id]} == {
            "Block B / Floor 1",
            "Block B / Floor 2",
        }


@pytest.mark.asyncio
async def test_skipping_the_blocks_step_still_creates_the_institution():
    """The wizard lets an owner skip naming blocks. That must produce a
    working institution with no locations, not a failed signup."""
    body = _payload(blocks=[], num_blocks=None)
    body.pop("num_blocks")

    async with await _client() as client:
        response = await client.post("/api/orgs", json=body)

    assert response.status_code == 201, f"{response.status_code} {response.text}"
    assert response.json()["blocks_created"] == 0

    async with AsyncSessionLocal() as session:
        org = (
            await session.execute(select(Organization).where(Organization.slug == body["org_slug"]))
        ).scalar_one()
        locations = (
            await session.execute(select(Location).where(Location.org_id == org.id))
        ).scalars().all()
        assert locations == []


@pytest.mark.asyncio
async def test_duplicate_block_names_are_merged_not_rejected():
    """Typing the same block twice in a wizard is a slip, not a reason to
    throw away everything else they entered."""
    body = _payload(
        blocks=[
            {"name": "Block A"},
            {"name": "block a"},   # same block, different case
            {"name": "  Block A "},  # same block, stray whitespace
            {"name": "Block B"},
        ]
    )

    async with await _client() as client:
        response = await client.post("/api/orgs", json=body)

    assert response.status_code == 201, f"{response.status_code} {response.text}"
    assert response.json()["blocks_created"] == 2

    async with AsyncSessionLocal() as session:
        org = (
            await session.execute(select(Organization).where(Organization.slug == body["org_slug"]))
        ).scalar_one()
        names = {
            l.name
            for l in (
                await session.execute(select(Location).where(Location.org_id == org.id))
            ).scalars().all()
        }
        assert names == {"Block A", "Block B"}


@pytest.mark.asyncio
async def test_a_place_google_does_not_recognise_creates_nothing():
    """A fabricated place id is a 422, and no institution is left behind."""
    body = _payload(place={"place_id": "ChIJunknownPlace0001"})
    async with await _client() as client:
        response = await client.post("/api/orgs", json=body)

    assert response.status_code == 422, response.text
    async with AsyncSessionLocal() as session:
        org = (
            await session.execute(select(Organization).where(Organization.slug == body["org_slug"]))
        ).scalar_one_or_none()
        assert org is None


@pytest.mark.asyncio
async def test_owner_can_change_the_location():
    async with await _client() as client:
        created = await client.post("/api/orgs", json=_payload())
        assert created.status_code == 201, created.text
        token = created.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        changed = await client.patch(
            "/api/orgs/me", json={"place": {"place_id": "ChIJmovedTestPlace02"}}, headers=headers
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["google_place_id"] == "ChIJmovedTestPlace02"
        assert changed.json()["google_maps_url"] == FAKE_PLACE.google_maps_url

        rejected = await client.patch(
            "/api/orgs/me", json={"place": {"place_id": "ChIJunknownPlace0001"}}, headers=headers
        )
        assert rejected.status_code == 422
        # A failed change must leave the saved location alone.
        profile = await client.get("/api/orgs/me", headers=headers)
        assert profile.json()["google_place_id"] == "ChIJmovedTestPlace02"
