"""Tests for the circle's calendar entity."""

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.homebears.const import CONF_CALENDAR

from .conftest import CIRCLE_URL, calendar_item, register_api, register_new_areas, requested, setup_integration

CALENDAR = "calendar.flat"


def with_options(entry: MockConfigEntry, **options) -> MockConfigEntry:
    return MockConfigEntry(
        domain=entry.domain,
        title=entry.title,
        unique_id=entry.unique_id,
        data=dict(entry.data),
        options={**entry.options, **options},
    )


async def test_the_calendar_shows_the_next_event(hass: HomeAssistant, mock_api, config_entry: MockConfigEntry) -> None:
    await setup_integration(hass, config_entry)

    state = hass.states.get(CALENDAR)
    assert state.state == STATE_OFF
    assert state.attributes["message"] == "Football"
    assert state.attributes["all_day"] is False
    assert state.attributes["start_time"] == "2026-11-25 09:00:00"  # 18:00 in Berlin, Home Assistant's US/Pacific


async def test_an_all_day_item_of_today_is_on(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    register_new_areas(aioclient_mock, agenda=[calendar_item("meal:m1", "Dinner · Lasagne", "2026-11-24")])
    register_api(aioclient_mock)
    await setup_integration(hass, config_entry)

    state = hass.states.get(CALENDAR)
    assert state.state == STATE_ON
    assert state.attributes["message"] == "Dinner · Lasagne"
    assert state.attributes["all_day"] is True


async def test_events_of_a_long_range_are_fetched_in_62_day_steps(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    aioclient_mock.get(
        f"{CIRCLE_URL}/calendar",
        json={
            "data": [
                calendar_item("e2", "Holiday", "2026-12-24"),
                calendar_item(
                    "e3",
                    "Dentist",
                    "2027-02-01",
                    starts_at="2027-02-01T10:00:00+01:00",
                    ends_at="2027-02-01T11:00:00+01:00",
                ),
            ]
        },
    )
    await setup_integration(hass, config_entry)

    answer = await hass.services.async_call(
        "calendar",
        "get_events",
        {"entity_id": CALENDAR, "start_date_time": "2026-11-24T00:00:00", "end_date_time": "2027-03-01T00:00:00"},
        blocking=True,
        return_response=True,
    )

    ranges = [(url.query["from"], url.query["to"]) for url in requested(aioclient_mock, "/calendar")]
    assert ranges == [("2026-11-24", "2027-01-24"), ("2027-01-25", "2027-03-01")]
    # Both requests answered both items; each is listed once.
    events = answer[CALENDAR]["events"]
    assert [(e["summary"], e["start"], e["end"]) for e in events] == [
        ("Holiday", "2026-12-24", "2026-12-25"),
        ("Dentist", "2027-02-01T10:00:00+01:00", "2027-02-01T11:00:00+01:00"),
    ]


async def test_no_calendar_when_switched_off(hass: HomeAssistant, mock_api, config_entry: MockConfigEntry) -> None:
    await setup_integration(hass, with_options(config_entry, **{CONF_CALENDAR: False}))

    assert hass.states.get(CALENDAR) is None


async def test_a_key_without_calendar_read_makes_the_calendar_unavailable(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    register_new_areas(aioclient_mock, agenda=None)
    register_api(aioclient_mock)
    await setup_integration(hass, config_entry)

    assert hass.states.get(CALENDAR).state == STATE_UNAVAILABLE
    assert hass.states.get("todo.groceries").state == "2"


async def test_switching_the_calendar_off_removes_it(
    hass: HomeAssistant, mock_api, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    registry = er.async_get(hass)
    assert registry.async_get(CALENDAR) is not None

    hass.config_entries.async_update_entry(config_entry, options={**config_entry.options, CONF_CALENDAR: False})
    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()

    assert registry.async_get(CALENDAR) is None
    assert registry.async_get("sensor.flat_my_balance") is not None
