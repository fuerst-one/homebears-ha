"""Shared fixtures for the Homebears tests."""

from collections.abc import Generator
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.homebears.const import (
    CONF_BASE_URL,
    CONF_CIRCLE_ID,
    CONF_HOUSEHOLDS,
    CONF_SHOPPING_LISTS,
    DOMAIN,
)

BASE_URL = "https://api.homebears.test/api/v1"
API_KEY = "hb_test_key"
CIRCLE_ID = "c1"
HOUSEHOLD_ID = "h1"
LIST_ID = "l1"
OTHER_LIST_ID = "l2"
CIRCLE_URL = f"{BASE_URL}/circles/{CIRCLE_ID}"
LIST_URL = f"{CIRCLE_URL}/shopping-lists/{LIST_ID}"
HOUSEHOLD_URL = f"{CIRCLE_URL}/households/{HOUSEHOLD_ID}"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> Generator[None]:
    yield


@pytest.fixture(autouse=True)
def frozen_today(freezer: FrozenDateTimeFactory) -> None:
    """Tuesday 2026-11-24 in Berlin: this week runs from Monday the 23rd to Sunday the 29th."""
    freezer.move_to("2026-11-24T08:00:00+00:00")


def page(data: list[dict[str, Any]], page_number: int = 1, last_page: int = 1) -> dict[str, Any]:
    return {"data": data, "meta": {"page": page_number, "per_page": 100, "total": len(data), "last_page": last_page}}


def circle(circle_id: str = CIRCLE_ID, name: str = "Flat") -> dict[str, Any]:
    return {"id": circle_id, "name": name, "currency": "EUR", "my_role": "owner"}


def household(household_id: str = HOUSEHOLD_ID, name: str = "Home", timezone: str = "Europe/Berlin") -> dict[str, Any]:
    return {"id": household_id, "circle_id": CIRCLE_ID, "name": name, "icon": "house", "timezone": timezone}


def shopping_list(
    list_id: str = LIST_ID, name: str = "Groceries", open_count: int = 2, checked_count: int = 1
) -> dict[str, Any]:
    return {
        "id": list_id,
        "circle_id": CIRCLE_ID,
        "household_id": None,
        "name": name,
        "icon": None,
        "archived_at": None,
        "open_count": open_count,
        "checked_count": checked_count,
        "updated_at": "2026-11-24T08:00:00.000000Z",
    }


def item(item_id: str, name: str, quantity: str | None = None, checked: bool = False) -> dict[str, Any]:
    return {
        "id": item_id,
        "name": name,
        "quantity": quantity,
        "note": None,
        "categories": None,
        "checked_at": "2026-11-24T07:00:00.000000Z" if checked else None,
        "checked_by_user_id": None,
        "created_by_user_id": "u1",
    }


def occurrence(
    occurrence_id: str,
    task_id: str,
    name: str,
    due_on: str = "2026-11-24",
    assignee: dict[str, str] | None = None,
    pool: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": occurrence_id,
        "cleaning_task_id": task_id,
        "household_id": HOUSEHOLD_ID,
        "due_on": due_on,
        "status": "open",
        "task": {
            "id": task_id,
            "name": name,
            "icon": "broom",
            "area": "Kitchen",
            "points": 1,
            "pool_user_ids": pool if pool is not None else ["u1", "u2"],
        },
        "assignee": assignee if assignee is not None else {"id": "u1", "name": "Anna"},
    }


def member(user_id: str, name: str) -> dict[str, Any]:
    return {
        "user_id": user_id,
        "name": name,
        "email": f"{user_id}@example.com",
        "avatar_url": None,
        "role": "member",
        "is_child": False,
        "joined_at": "2026-11-01T08:00:00.000000Z",
    }


MEMBERS = [member("u1", "Anna"), member("u2", "Ben")]


def pantry_item(
    item_id: str,
    name: str,
    quantity: float | None = None,
    status: str = "staple",
    expiry: str | None = None,
    unit: str | None = None,
    household_id: str | None = None,
) -> dict[str, Any]:
    return {
        "id": item_id,
        "household_id": household_id,
        "name": name,
        "quantity": quantity,
        "unit": unit,
        "low_threshold": None,
        "location": None,
        "best_before": "2026-11-25" if expiry else None,
        "tracked": quantity is not None,
        "status": status,
        "is_low": status in ("low", "out"),
        "expiry": expiry,
        "created_at": "2026-11-24T08:00:00.000000Z",
        "updated_at": "2026-11-24T08:00:00.000000Z",
    }


PANTRY = [
    pantry_item("p1", "Salt"),
    pantry_item("p2", "Coffee beans", 0, "out", unit="packs"),
    pantry_item("p3", "Milk", 2, "ok", expiry="soon", unit="l"),
]


def chore(task_id: str, name: str, on_demand: bool = False) -> dict[str, Any]:
    return {"id": task_id, "household_id": HOUSEHOLD_ID, "name": name, "on_demand": on_demand, "paused": False}


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Flat",
        unique_id=CIRCLE_ID,
        data={CONF_BASE_URL: BASE_URL, CONF_API_KEY: API_KEY, CONF_CIRCLE_ID: CIRCLE_ID},
        options={CONF_SHOPPING_LISTS: [LIST_ID], CONF_HOUSEHOLDS: [HOUSEHOLD_ID]},
    )


@pytest.fixture
def mock_api(aioclient_mock: AiohttpClientMocker) -> AiohttpClientMocker:
    """A circle with one household, two lists (one selected), two chores due today and a pantry."""
    register_api(aioclient_mock)
    return aioclient_mock


def meal(
    day: str,
    slot: str,
    text: str | None = None,
    recipe: tuple[str, str] | None = None,
    cooked=None,
    dish_id: str | None = None,
) -> dict:
    """One planned dish; a slot may hold several, listed in the order the household gave them."""
    return {
        "id": dish_id or f"m-{day}-{slot}",
        "household_id": HOUSEHOLD_ID,
        "date": day,
        "slot": slot,
        "recipe": None if recipe is None else {"id": recipe[0], "title": recipe[1], "servings": 4, "image_url": None},
        "text": text,
        "servings": None,
        "cooked": cooked,
        "cooked_at": None,
        "cooked_by_user_id": None,
        "updated_at": "2026-11-24T08:00:00.000000Z",
    }


MEAL_PLAN = [
    meal("2026-11-24", "breakfast", text="Porridge"),
    meal("2026-11-24", "dinner", recipe=("r1", "Lasagne")),
    meal("2026-11-25", "dinner", text="Soup"),
]


def calendar_item(item_id: str, title: str, day: str = "2026-11-24", **timed: str) -> dict[str, Any]:
    """An all-day item, or a timed one with `starts_at` and `ends_at`."""
    return {
        "id": item_id,
        "source": "feed",
        "title": title,
        "all_day": not timed,
        "start_date": day,
        "end_date": day,
        "starts_at": timed.get("starts_at"),
        "ends_at": timed.get("ends_at"),
        "timezone": "Europe/Berlin",
        "household_id": None,
        "feed_id": "f1",
        "color": None,
        "status": None,
        "path": "/calendar",
    }


AGENDA = [
    calendar_item(
        "e1", "Football", "2026-11-25", starts_at="2026-11-25T18:00:00+01:00", ends_at="2026-11-25T19:30:00+01:00"
    )
]


def dashboard(agenda: list[dict[str, Any]] | None = AGENDA, net_minor: int | None = -1250) -> dict[str, Any]:
    """`None` leaves a section out, as the API does for a key without its scope."""
    data: dict[str, Any] = {"actions": [], "shopping": []}
    if agenda is not None:
        data |= {"agenda": agenda, "today": {CIRCLE_ID: "2026-11-24"}}
    if net_minor is not None:
        data["balances"] = [{"circle_id": CIRCLE_ID, "currency": "EUR", "net_minor": net_minor}]
    return {"data": data}


def bill_due(due_id: str, title: str, due_on: str = "2026-11-24", amount_minor: int = 120000) -> dict[str, Any]:
    return {
        "id": due_id,
        "bill_id": f"b-{due_id}",
        "title": title,
        "due_on": due_on,
        "status": "pending",
        "amount_minor": amount_minor,
        "currency": "EUR",
        "paid_by_user_id": "u1",
        "household_id": None,
        "expense_id": None,
        "booked_by_user_id": None,
    }


BILL_DUES = [bill_due("d1", "Rent", "2026-11-22"), bill_due("d2", "Internet", "2026-11-24", 3999)]


def bill(bill_id: str, title: str, next_due_on: str | None, amount_minor: int = 120000) -> dict[str, Any]:
    """A recurring bill; `next_due_on` is None while it is paused."""
    return {
        "id": bill_id,
        "title": title,
        "amount_minor": amount_minor,
        "currency": "EUR",
        "paid_by_user_id": "u2",
        "frequency": "monthly",
        "next_due_on": next_due_on,
        "mode": "confirm",
        "paused": next_due_on is None,
        "pending_count": 0,
    }


BILLS = [bill("b-d1", "Rent", "2026-12-22"), bill("b-d2", "Internet", "2026-12-24", 3999), bill("b3", "Gym", None)]


def notification(notification_id: str, title: str, created_at: str = "2026-11-24T07:00:00.000000Z") -> dict[str, Any]:
    return {
        "id": notification_id,
        "event": "shopping.items_added",
        "circle_id": CIRCLE_ID,
        "title": title,
        "body": f"{title} body",
        "path": f"/c/{CIRCLE_ID}/shopping",
        "read_at": None,
        "created_at": created_at,
    }


# Newest first, as the API lists them.
NOTIFICATIONS = [notification("n2", "Ben paid rent", "2026-11-24T07:30:00Z"), notification("n1", "Anna added milk")]


SCOPE_ERROR_BODY = {"error": {"code": "insufficient_scope", "message": "Missing scope.", "details": {}}}


def scope_error(scope: str) -> dict[str, Any]:
    return {"error": {"code": "insufficient_scope", "message": "Missing scope.", "details": {"required_scope": scope}}}


def register_new_areas(
    aioclient_mock: AiohttpClientMocker,
    notifications: list[dict[str, Any]] = NOTIFICATIONS,
    agenda: list[dict[str, Any]] | None = AGENDA,
    old_key: bool = False,
    meal_plan: list[dict[str, Any]] = MEAL_PLAN,
) -> None:
    """Meals, calendar, money and notifications; `old_key` answers them like a key with only the four old scopes."""
    if old_key:
        aioclient_mock.get(f"{HOUSEHOLD_URL}/meal-plan", status=403, json=scope_error("meals:read"))
        aioclient_mock.get(f"{BASE_URL}/notifications", status=403, json=scope_error("notifications:read"))
        aioclient_mock.get(f"{CIRCLE_URL}/bill-dues", status=403, json=scope_error("money:read"))
        aioclient_mock.get(f"{CIRCLE_URL}/bills", status=403, json=scope_error("money:read"))
        aioclient_mock.get(f"{BASE_URL}/dashboard", json=dashboard(agenda=None, net_minor=None))
        return
    aioclient_mock.get(f"{HOUSEHOLD_URL}/meal-plan", json={"data": meal_plan})
    aioclient_mock.get(f"{BASE_URL}/notifications", json=page(notifications))
    aioclient_mock.get(f"{CIRCLE_URL}/bill-dues", json=page(BILL_DUES))
    aioclient_mock.get(f"{CIRCLE_URL}/bills", json=page(BILLS))
    aioclient_mock.get(f"{BASE_URL}/dashboard", json=dashboard(agenda=agenda))


def register_api(
    aioclient_mock: AiohttpClientMocker,
    pantry: list[dict[str, Any]] | None = PANTRY,
    old_key: bool = False,
    meal_plan: list[dict[str, Any]] = MEAL_PLAN,
) -> None:
    """The mocks of `mock_api`; `pantry=None` answers the pantry with a missing scope, `old_key=True` the new
    areas like a key with only the four scopes of v0.1."""
    aioclient_mock.get(f"{BASE_URL}/circles", json=page([circle()]))
    aioclient_mock.get(f"{CIRCLE_URL}/households", json=page([household()]))
    aioclient_mock.get(f"{CIRCLE_URL}/members", json=page(MEMBERS))
    aioclient_mock.get(
        f"{CIRCLE_URL}/shopping-lists",
        json=page([shopping_list(), shopping_list(OTHER_LIST_ID, "Hardware", 0, 0)]),
    )
    aioclient_mock.get(
        f"{LIST_URL}/items",
        json=page([item("i1", "Eggs"), item("i2", "Oat milk", quantity="2"), item("i3", "Bread", checked=True)]),
    )
    aioclient_mock.get(f"{CIRCLE_URL}/shopping-lists/{OTHER_LIST_ID}/items", json=page([]))
    aioclient_mock.get(
        f"{HOUSEHOLD_URL}/occurrences",
        json=page([occurrence("o1", "t1", "Empty the dishwasher"), occurrence("o2", "t2", "Take out the bins")]),
    )
    aioclient_mock.get(
        f"{HOUSEHOLD_URL}/cleaning-tasks",
        json=page(
            [chore("t1", "Empty the dishwasher"), chore("t2", "Take out the bins"), chore("t3", "Laundry", True)]
        ),
    )
    if pantry is None:
        aioclient_mock.get(f"{CIRCLE_URL}/pantry", status=403, json=SCOPE_ERROR_BODY)
    else:
        aioclient_mock.get(f"{CIRCLE_URL}/pantry", json={"data": pantry})
    register_new_areas(aioclient_mock, old_key=old_key, meal_plan=meal_plan)


async def setup_integration(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def writes(aioclient_mock: AiohttpClientMocker) -> list[tuple[str, str, Any]]:
    """Every request but the reads, as (method, url, body)."""
    return [(method, str(url), body) for method, url, body, _ in aioclient_mock.mock_calls if method != "GET"]


def requested(aioclient_mock: AiohttpClientMocker, path_end: str) -> list[Any]:
    """The URLs of the GET requests whose path ends with `path_end`."""
    return [url for method, url, _, _ in aioclient_mock.mock_calls if method == "GET" and url.path.endswith(path_end)]
