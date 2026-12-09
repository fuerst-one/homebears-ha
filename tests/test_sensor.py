"""Tests for the Homebears sensors."""

from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from .conftest import CIRCLE_URL, HOUSEHOLD_URL, SCOPE_ERROR_BODY, occurrence, page, register_api, setup_integration


def chore_attribute(
    occurrence_id: str,
    chore_id: str,
    name: str,
    due_on: str = "2026-11-24",
    assignee: str | None = "Anna",
    assignee_id: str | None = "u1",
) -> dict[str, Any]:
    return {
        "occurrence_id": occurrence_id,
        "chore_id": chore_id,
        "name": name,
        "icon": "broom",
        "area": "Kitchen",
        "due_on": due_on,
        "assignee": assignee,
        "assignee_id": assignee_id,
        "pool": ["u1", "u2"],
    }


def register_week(aioclient_mock: AiohttpClientMocker) -> None:
    """Today is Tuesday the 24th: one chore from last week, one from Monday, one today, one on Friday."""
    # Registered before the defaults: the first matching mock answers.
    aioclient_mock.get(
        f"{HOUSEHOLD_URL}/occurrences",
        json=page(
            [
                occurrence("o4", "t4", "Water the plants", due_on="2026-11-27"),
                occurrence("o1", "t1", "Empty the dishwasher"),
                occurrence("o3", "t3", "Mop the floor", due_on="2026-11-23", assignee={}),
                occurrence("o2", "t2", "Clean the bathroom", due_on="2026-11-20"),
            ]
        ),
    )
    register_api(aioclient_mock)


async def test_open_items_sensor(hass: HomeAssistant, mock_api, config_entry: MockConfigEntry) -> None:
    await setup_integration(hass, config_entry)

    state = hass.states.get("sensor.groceries_open_items")

    assert state.state == "2"
    assert state.attributes["name"] == "Groceries"
    assert state.attributes["checked_count"] == 1
    assert state.attributes["updated_at"] == "2026-11-24T08:00:00.000000Z"
    assert state.attributes["unit_of_measurement"] == "items"


async def test_only_selected_lists_get_entities(hass: HomeAssistant, mock_api, config_entry: MockConfigEntry) -> None:
    await setup_integration(hass, config_entry)

    assert hass.states.get("sensor.hardware_open_items") is None


async def test_chores_open_today_sensor(hass: HomeAssistant, mock_api, config_entry: MockConfigEntry) -> None:
    await setup_integration(hass, config_entry)

    state = hass.states.get("sensor.home_chores_open_today")

    assert state.state == "2"
    assert state.attributes["chores"] == [
        chore_attribute("o1", "t1", "Empty the dishwasher"),
        chore_attribute("o2", "t2", "Take out the bins"),
    ]
    assert state.attributes["names"] == "Empty the dishwasher, Take out the bins"


async def test_chores_are_split_into_today_this_week_and_overdue(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    register_week(aioclient_mock)

    await setup_integration(hass, config_entry)

    today = hass.states.get("sensor.home_chores_open_today")
    assert today.state == "1"
    assert today.attributes["names"] == "Empty the dishwasher"

    this_week = hass.states.get("sensor.home_chores_this_week")
    assert this_week.state == "3"
    assert this_week.attributes["unit_of_measurement"] == "chores"
    assert this_week.attributes["chores"] == [
        chore_attribute("o3", "t3", "Mop the floor", due_on="2026-11-23", assignee=None, assignee_id=None),
        chore_attribute("o1", "t1", "Empty the dishwasher"),
        chore_attribute("o4", "t4", "Water the plants", due_on="2026-11-27"),
    ]

    overdue = hass.states.get("sensor.home_chores_overdue")
    assert overdue.state == "1"
    assert overdue.attributes["chores"] == [chore_attribute("o2", "t2", "Clean the bathroom", due_on="2026-11-20")]
    assert overdue.attributes["names"] == "Clean the bathroom"


async def test_one_request_covers_the_overdue_window_and_this_week(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)

    occurrence_calls = [
        url for _, url, _, _ in aioclient_mock.mock_calls if str(url).startswith(f"{HOUSEHOLD_URL}/occ")
    ]
    assert len(occurrence_calls) == 1
    assert occurrence_calls[0].query["status"] == "open"
    assert occurrence_calls[0].query["from"] == "2026-10-25"
    assert occurrence_calls[0].query["to"] == "2026-11-29"


async def test_today_is_the_households_date(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_api,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-11-29T23:30:00+00:00")

    await setup_integration(hass, config_entry)

    # Sunday night in UTC is already Monday in Berlin, so the window is next week's.
    occurrence_calls = [url for _, url, _, _ in aioclient_mock.mock_calls if str(url).startswith(HOUSEHOLD_URL)]
    assert occurrence_calls[0].query["from"] == "2026-10-31"
    assert occurrence_calls[0].query["to"] == "2026-12-06"


async def test_the_split_follows_the_households_date(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-11-29T23:30:00+00:00")
    aioclient_mock.get(
        f"{HOUSEHOLD_URL}/occurrences",
        json=page(
            [
                occurrence("o1", "t1", "Empty the dishwasher", due_on="2026-11-29"),
                occurrence("o2", "t2", "Take out the bins", due_on="2026-11-30"),
            ]
        ),
    )
    register_api(aioclient_mock)

    await setup_integration(hass, config_entry)

    # Still Sunday in UTC, but Monday in Berlin: Sunday's chore is overdue and Monday's is today's.
    assert hass.states.get("sensor.home_chores_overdue").attributes["chores"][0]["occurrence_id"] == "o1"
    assert [c["occurrence_id"] for c in hass.states.get("sensor.home_chores_open_today").attributes["chores"]] == ["o2"]
    assert [c["occurrence_id"] for c in hass.states.get("sensor.home_chores_this_week").attributes["chores"]] == ["o2"]


async def test_members_sensor(hass: HomeAssistant, mock_api, config_entry: MockConfigEntry) -> None:
    await setup_integration(hass, config_entry)

    state = hass.states.get("sensor.flat_members")

    assert state.state == "2"
    assert state.attributes["members"] == [{"id": "u1", "name": "Anna"}, {"id": "u2", "name": "Ben"}]


async def test_members_sensor_is_unavailable_when_members_cannot_be_read(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    aioclient_mock.get(f"{CIRCLE_URL}/members", status=403, json=SCOPE_ERROR_BODY)
    register_api(aioclient_mock)

    await setup_integration(hass, config_entry)

    assert hass.states.get("sensor.flat_members").state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.home_chores_this_week").state == "2"
