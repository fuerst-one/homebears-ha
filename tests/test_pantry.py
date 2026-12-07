"""Tests for the pantry: its sensors, the low-stock event and the pantry actions."""

import pytest
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.homebears.const import CONF_PANTRY, DOMAIN, EVENT_PANTRY_LOW_STOCK

from .conftest import CIRCLE_URL, HOUSEHOLD_ID, PANTRY, pantry_item, register_api, setup_integration

LOW = "sensor.flat_pantry_low_stock"
EXPIRING = "sensor.flat_pantry_expiring"
ITEMS = "sensor.flat_pantry_items"
HOME_LOW = "sensor.home_pantry_low_stock"
HOME_ITEMS = "sensor.home_pantry_items"


@pytest.fixture
def pantry_entry(config_entry: MockConfigEntry) -> MockConfigEntry:
    return MockConfigEntry(
        domain=config_entry.domain,
        title=config_entry.title,
        unique_id=config_entry.unique_id,
        data=dict(config_entry.data),
        options={**config_entry.options, CONF_PANTRY: True},
    )


async def test_pantry_sensors(hass: HomeAssistant, mock_api, pantry_entry: MockConfigEntry) -> None:
    await setup_integration(hass, pantry_entry)

    low = hass.states.get(LOW)
    assert low.state == "1"
    assert low.attributes["names"] == "Coffee beans"
    assert low.attributes["items"][0] == {
        "id": "p2",
        "name": "Coffee beans",
        "quantity": 0,
        "unit": "packs",
        "status": "out",
        "location": None,
        "best_before": None,
    }
    expiring = hass.states.get(EXPIRING)
    assert expiring.state == "1"
    assert expiring.attributes["items"][0]["expiry"] == "soon"
    assert hass.states.get(ITEMS).state == "3"


async def test_no_pantry_entities_unless_selected(hass: HomeAssistant, mock_api, config_entry: MockConfigEntry) -> None:
    await setup_integration(hass, config_entry)

    assert hass.states.get(LOW) is None


async def test_a_key_without_the_pantry_scope_leaves_the_rest_working(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, pantry_entry: MockConfigEntry
) -> None:
    aioclient_mock.clear_requests()
    register_api(aioclient_mock, pantry=None)

    await setup_integration(hass, pantry_entry)

    assert hass.states.get("sensor.groceries_open_items").state == "2"
    assert hass.states.get(LOW) is None


async def test_an_item_running_low_fires_an_event_once(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_api,
    pantry_entry: MockConfigEntry,
) -> None:
    events = async_capture_events(hass, EVENT_PANTRY_LOW_STOCK)
    await setup_integration(hass, pantry_entry)
    # The first poll only learns what is low already.
    assert events == []

    milk_low = pantry_item("p3", "Milk", 1, "low", unit="l")
    for _ in range(2):
        aioclient_mock.clear_requests()
        register_api(aioclient_mock, pantry=[PANTRY[0], PANTRY[1], milk_low])
        await pantry_entry.runtime_data.async_refresh()
        await hass.async_block_till_done()

    assert len(events) == 1
    assert events[0].data == {
        "circle_id": "c1",
        "item_id": "p3",
        "name": "Milk",
        "status": "low",
        "quantity": 1,
        "unit": "l",
        "household_id": None,
    }
    assert hass.states.get(LOW).state == "2"


async def test_consume_and_restock_by_name(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, pantry_entry: MockConfigEntry
) -> None:
    aioclient_mock.post(f"{CIRCLE_URL}/pantry/p3/consume", json={"data": PANTRY[2]})
    aioclient_mock.post(f"{CIRCLE_URL}/pantry/p2/restock", json={"data": PANTRY[1]})
    await setup_integration(hass, pantry_entry)

    await hass.services.async_call(
        DOMAIN, "consume_pantry_item", {"entity_id": LOW, "item": "milk", "amount": 0.5}, blocking=True
    )
    await hass.services.async_call(
        DOMAIN, "restock_pantry_item", {"item": "Coffee beans", "quantity": 4}, blocking=True
    )

    bodies = {str(url): body for method, url, body, _ in aioclient_mock.mock_calls if method == "POST"}
    assert bodies[f"{CIRCLE_URL}/pantry/p3/consume"] == {"amount": 0.5}
    assert bodies[f"{CIRCLE_URL}/pantry/p2/restock"] == {"quantity": 4.0}


async def test_add_pantry_item_sends_the_stock(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, pantry_entry: MockConfigEntry
) -> None:
    aioclient_mock.post(f"{CIRCLE_URL}/pantry", json={"data": PANTRY[0]})
    await setup_integration(hass, pantry_entry)

    await hass.services.async_call(
        DOMAIN,
        "add_pantry_item",
        {
            "entity_id": ITEMS,
            "item": "Oat milk",
            "quantity": 2,
            "unit": "l",
            "location": "fridge",
            "best_before": "2026-12-01",
        },
        blocking=True,
    )

    body = next(body for method, url, body, _ in aioclient_mock.mock_calls if method == "POST")
    assert body == {"name": "Oat milk", "quantity": 2.0, "unit": "l", "location": "fridge", "best_before": "2026-12-01"}


async def test_unknown_item_and_wrong_target_are_refused(
    hass: HomeAssistant, mock_api, pantry_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, pantry_entry)

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "consume_pantry_item", {"item": "Caviar"}, blocking=True)
    assert err.value.translation_key == "pantry_item_not_found"

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "consume_pantry_item", {"entity_id": "sensor.groceries_open_items", "item": "Milk"}, blocking=True
        )
    assert err.value.translation_key == "not_a_homebears_pantry"


async def test_each_selected_household_shows_its_own_and_the_shared_stock(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, pantry_entry: MockConfigEntry
) -> None:
    aioclient_mock.clear_requests()
    register_api(
        aioclient_mock,
        pantry=[
            *PANTRY,
            pantry_item("p4", "Eggs", 0, "out", household_id=HOUSEHOLD_ID),
            pantry_item("p5", "Charcoal", 0, "out", household_id="h2"),
        ],
    )
    await setup_integration(hass, pantry_entry)

    # The circle's sensors count every pantry, the household's its own and the shared items.
    assert hass.states.get(LOW).state == "3"
    assert hass.states.get(HOME_LOW).attributes["names"] == "Coffee beans, Eggs"
    assert hass.states.get(HOME_ITEMS).state == "4"


async def test_a_household_pantry_sensor_targets_that_households_items(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, pantry_entry: MockConfigEntry
) -> None:
    aioclient_mock.clear_requests()
    register_api(
        aioclient_mock,
        pantry=[
            pantry_item("p6", "Milk", 1, "ok", household_id="h2"),
            pantry_item("p7", "Milk", 3, "ok", household_id=HOUSEHOLD_ID),
        ],
    )
    aioclient_mock.post(f"{CIRCLE_URL}/pantry/p7/consume", json={"data": PANTRY[2]})
    aioclient_mock.post(f"{CIRCLE_URL}/pantry", json={"data": PANTRY[0]})
    await setup_integration(hass, pantry_entry)

    await hass.services.async_call(
        DOMAIN, "consume_pantry_item", {"entity_id": HOME_LOW, "item": "milk"}, blocking=True
    )
    await hass.services.async_call(DOMAIN, "add_pantry_item", {"entity_id": HOME_ITEMS, "item": "Tea"}, blocking=True)

    posts = [(str(url), body) for method, url, body, _ in aioclient_mock.mock_calls if method == "POST"]
    assert (f"{CIRCLE_URL}/pantry/p7/consume", {}) in posts
    assert (f"{CIRCLE_URL}/pantry", {"name": "Tea", "household_id": HOUSEHOLD_ID}) in posts


async def test_the_circle_pantry_targets_the_shared_item_and_never_guesses_a_households(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, pantry_entry: MockConfigEntry
) -> None:
    aioclient_mock.clear_requests()
    register_api(
        aioclient_mock,
        pantry=[
            pantry_item("p6", "Milk", 1, "ok", household_id="h2"),
            pantry_item("p8", "Milk", 2, "ok"),
            pantry_item("p9", "Eggs", 6, "ok", household_id="h2"),
            pantry_item("p10", "Eggs", 4, "ok", household_id=HOUSEHOLD_ID),
            pantry_item("p11", "Tea", 4, "ok", household_id="h2"),
        ],
    )
    aioclient_mock.post(f"{CIRCLE_URL}/pantry/p8/consume", json={"data": PANTRY[2]})
    aioclient_mock.post(f"{CIRCLE_URL}/pantry/p11/consume", json={"data": PANTRY[2]})
    await setup_integration(hass, pantry_entry)

    await hass.services.async_call(DOMAIN, "consume_pantry_item", {"entity_id": LOW, "item": "milk"}, blocking=True)
    # One household's item is still found from the circle's pantry.
    await hass.services.async_call(DOMAIN, "consume_pantry_item", {"entity_id": LOW, "item": "tea"}, blocking=True)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "consume_pantry_item", {"entity_id": LOW, "item": "eggs"}, blocking=True)
    assert err.value.translation_key == "pantry_item_ambiguous"

    posts = [str(url) for method, url, _, _ in aioclient_mock.mock_calls if method == "POST"]
    assert posts == [f"{CIRCLE_URL}/pantry/p8/consume", f"{CIRCLE_URL}/pantry/p11/consume"]


async def test_household_pantry_sensors_become_unavailable_when_the_pantry_cannot_be_read(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, pantry_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, pantry_entry)
    assert hass.states.get(HOME_LOW).state == "1"

    aioclient_mock.clear_requests()
    register_api(aioclient_mock, pantry=None)
    await pantry_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get(HOME_LOW).state == STATE_UNAVAILABLE
    assert hass.states.get(HOME_ITEMS).state == STATE_UNAVAILABLE
    assert hass.states.get(LOW).state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.home_chores_open_today").state != STATE_UNAVAILABLE


async def test_deselecting_the_pantry_removes_the_household_pantry_entities(
    hass: HomeAssistant, mock_api, pantry_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, pantry_entry)
    registry = er.async_get(hass)
    assert registry.async_get(HOME_LOW) is not None

    hass.config_entries.async_update_entry(pantry_entry, options={**pantry_entry.options, CONF_PANTRY: False})
    await hass.config_entries.async_reload(pantry_entry.entry_id)
    await hass.async_block_till_done()

    assert registry.async_get(HOME_LOW) is None
    assert registry.async_get(HOME_ITEMS) is None
    assert registry.async_get(LOW) is None
    assert registry.async_get("sensor.home_chores_open_today") is not None
