"""Tests for the chores to-do list, skip_chore, claim_chore and add_low_stock_to_shopping_list."""

import uuid
from typing import Any

import pytest
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.homebears.const import DOMAIN

from .conftest import CIRCLE_URL, HOUSEHOLD_URL, LIST_ID, occurrence, page, register_api, setup_integration, writes

CHORES = "todo.home_chores"


async def todo_items(hass: HomeAssistant) -> list[dict[str, Any]]:
    answer = await hass.services.async_call(
        "todo", "get_items", {ATTR_ENTITY_ID: CHORES}, blocking=True, return_response=True
    )
    return answer[CHORES]["items"]


async def test_the_chores_list_holds_what_is_due_by_today_and_the_on_demand_chores(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    aioclient_mock.get(
        f"{HOUSEHOLD_URL}/occurrences",
        json=page(
            [
                occurrence("o0", "t0", "Water the plants", due_on="2026-11-20"),
                occurrence("o1", "t1", "Empty the dishwasher"),
                occurrence("o5", "t5", "Mop the floor", due_on="2026-11-26"),
            ]
        ),
    )
    register_api(aioclient_mock)
    await setup_integration(hass, config_entry)

    items = await todo_items(hass)

    assert [(i["uid"], i["summary"], i.get("due"), i["status"]) for i in items] == [
        ("o0", "Water the plants", "2026-11-20", "needs_action"),
        ("o1", "Empty the dishwasher", "2026-11-24", "needs_action"),
        ("t3", "Laundry", None, "needs_action"),
    ]
    assert items[0]["description"] == "Anna"
    assert hass.states.get(CHORES).state == "3"


async def test_checking_a_chore_off_completes_it(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    aioclient_mock.post(f"{HOUSEHOLD_URL}/occurrences/o1/complete", json={"data": {}})
    aioclient_mock.post(f"{HOUSEHOLD_URL}/cleaning-tasks/t3/complete", status=201, json={"data": {}})
    await setup_integration(hass, config_entry)

    for summary in ("Empty the dishwasher", "Laundry"):
        await hass.services.async_call(
            "todo", "update_item", {ATTR_ENTITY_ID: CHORES, "item": summary, "status": "completed"}, blocking=True
        )

    assert writes(aioclient_mock) == [
        ("POST", f"{HOUSEHOLD_URL}/occurrences/o1/complete", {}),
        ("POST", f"{HOUSEHOLD_URL}/cleaning-tasks/t3/complete", {}),
    ]


async def test_chores_cannot_be_renamed_added_or_removed(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "todo", "update_item", {ATTR_ENTITY_ID: CHORES, "item": "o1", "rename": "Dishes"}, blocking=True
        )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("todo", "add_item", {ATTR_ENTITY_ID: CHORES, "item": "Dishes"}, blocking=True)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("todo", "remove_item", {ATTR_ENTITY_ID: CHORES, "item": "o1"}, blocking=True)

    assert writes(aioclient_mock) == []


async def test_skip_a_chore_by_name_and_claim_one_by_occurrence(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    aioclient_mock.post(f"{HOUSEHOLD_URL}/occurrences/o2/skip", json={"data": {}})
    aioclient_mock.post(f"{HOUSEHOLD_URL}/occurrences/o1/claim", json={"data": {}})
    await setup_integration(hass, config_entry)

    skipped = await hass.services.async_call(
        DOMAIN, "skip_chore", {"chore": "take out the bins"}, blocking=True, return_response=True
    )
    claimed = await hass.services.async_call(
        DOMAIN, "claim_chore", {ATTR_ENTITY_ID: CHORES, "occurrence_id": "o1"}, blocking=True, return_response=True
    )

    assert skipped == {"skipped": True, "occurrence_id": "o2"}
    assert claimed == {"claimed": True, "occurrence_id": "o1"}
    assert writes(aioclient_mock) == [
        ("POST", f"{HOUSEHOLD_URL}/occurrences/o2/skip", None),
        ("POST", f"{HOUSEHOLD_URL}/occurrences/o1/claim", None),
    ]


async def test_an_on_demand_chore_cannot_be_skipped(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "skip_chore", {"chore": "Laundry"}, blocking=True)

    assert err.value.translation_key == "chore_not_open_today"
    assert writes(aioclient_mock) == []


async def test_add_low_stock_to_shopping_list(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    aioclient_mock.post(
        f"{CIRCLE_URL}/pantry/shopping", status=201, json={"data": {"added": 2, "shopping_list_id": LIST_ID}}
    )
    await setup_integration(hass, config_entry)

    answer = await hass.services.async_call(
        DOMAIN,
        "add_low_stock_to_shopping_list",
        {ATTR_ENTITY_ID: "todo.groceries", "request_id": "low-1"},
        blocking=True,
        return_response=True,
    )

    assert answer == {"added": 2}
    [(_method, url, body, headers)] = [c for c in aioclient_mock.mock_calls if c[0] == "POST"]
    assert (url.path, body) == ("/api/v1/circles/c1/pantry/shopping", {"shopping_list_id": LIST_ID})
    key = "homebears-ha:add_low_stock_to_shopping_list:c1:low-1"
    assert headers["Idempotency-Key"] == str(uuid.uuid5(uuid.NAMESPACE_URL, key))
