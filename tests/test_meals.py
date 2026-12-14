"""Tests for the meal sensors and the meal actions."""

import pytest
import voluptuous as vol
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.homebears.const import DOMAIN

from .conftest import HOUSEHOLD_URL, LIST_ID, MEAL_PLAN, meal, register_api, requested, setup_integration, writes


def preview_line(name: str, quantity_text: str | None, optional: bool = False, in_pantry: bool = False) -> dict:
    return {
        "key": name.lower(),
        "name": name,
        "quantity": None,
        "unit": None,
        "quantity_text": quantity_text,
        "recipes": ["Lasagne"],
        "note": "Lasagne",
        "optional": optional,
        "in_pantry": in_pantry,
    }


async def test_one_sensor_per_slot_shows_todays_meal(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)

    assert hass.states.get("sensor.home_breakfast").state == "Porridge"
    assert hass.states.get("sensor.home_lunch").state == STATE_UNKNOWN
    dinner = hass.states.get("sensor.home_dinner")
    assert dinner.state == "Lasagne"
    assert dinner.attributes["recipe_id"] == "r1"
    assert dinner.attributes["cooked"] is None
    assert dinner.attributes["tomorrow"] == "Soup"
    assert dinner.attributes["dishes"] == [
        {"id": "m-2026-11-24-dinner", "title": "Lasagne", "recipe_id": "r1", "cooked": None}
    ]
    # Today and tomorrow in the household's timezone.
    [url] = requested(aioclient_mock, "/meal-plan")
    assert (url.query["from"], url.query["to"]) == ("2026-11-24", "2026-11-25")


async def test_a_key_without_meals_read_leaves_the_meal_sensors_unavailable(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    register_api(aioclient_mock, old_key=True)
    await setup_integration(hass, config_entry)

    assert hass.states.get("sensor.home_dinner").state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.home_chores_open_today").state == "2"


async def test_set_meal_cooked_and_not_cooked(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    aioclient_mock.post(f"{HOUSEHOLD_URL}/meal-plan/2026-11-24/dinner/cooked", json={"data": MEAL_PLAN[1]})
    aioclient_mock.delete(f"{HOUSEHOLD_URL}/meal-plan/2026-11-23/lunch/cooked", json={"data": MEAL_PLAN[1]})
    await setup_integration(hass, config_entry)

    await hass.services.async_call(
        DOMAIN, "set_meal_cooked", {"entity_id": "sensor.home_dinner", "slot": "dinner"}, blocking=True
    )
    await hass.services.async_call(
        DOMAIN, "set_meal_cooked", {"slot": "lunch", "date": "2026-11-23", "cooked": False}, blocking=True
    )

    assert writes(aioclient_mock) == [
        ("POST", f"{HOUSEHOLD_URL}/meal-plan/2026-11-24/dinner/cooked", None),
        ("DELETE", f"{HOUSEHOLD_URL}/meal-plan/2026-11-23/lunch/cooked", None),
    ]


TWO_DISH_DINNER = [
    meal("2026-11-24", "dinner", recipe=("r2", "Lemon chicken"), cooked=True, dish_id="d-chicken"),
    meal("2026-11-24", "dinner", text="Honey carrots", dish_id="d-carrots"),
    meal("2026-11-25", "dinner", text="Soup", dish_id="d-soup"),
    meal("2026-11-25", "dinner", text="Bread", dish_id="d-bread"),
]


async def test_a_slot_with_several_dishes_joins_them_and_lists_each(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    register_api(aioclient_mock, meal_plan=TWO_DISH_DINNER)
    await setup_integration(hass, config_entry)

    dinner = hass.states.get("sensor.home_dinner")
    assert dinner.state == "Lemon chicken + Honey carrots"
    assert dinner.attributes["dishes"] == [
        {"id": "d-chicken", "title": "Lemon chicken", "recipe_id": "r2", "cooked": True},
        {"id": "d-carrots", "title": "Honey carrots", "recipe_id": None, "cooked": None},
    ]
    # The first dish's recipe, as before several dishes; cooked only once every dish is decided alike.
    assert dinner.attributes["recipe_id"] == "r2"
    assert dinner.attributes["cooked"] is None
    assert dinner.attributes["tomorrow"] == "Soup + Bread"


@pytest.mark.parametrize(
    ("first", "second", "slot_cooked"), [(True, True, True), (False, False, False), (True, False, None)]
)
async def test_a_slot_counts_as_cooked_when_every_dish_is(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    first: bool,
    second: bool,
    slot_cooked: bool | None,
) -> None:
    register_api(
        aioclient_mock,
        meal_plan=[
            meal("2026-11-24", "dinner", text="Rice", cooked=first, dish_id="d1"),
            meal("2026-11-24", "dinner", text="Curry", cooked=second, dish_id="d2"),
        ],
    )
    await setup_integration(hass, config_entry)

    assert hass.states.get("sensor.home_dinner").attributes["cooked"] is slot_cooked


async def test_a_long_list_of_dishes_is_cut_to_fit_the_state(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    dishes = [meal("2026-11-24", "dinner", text=f"Dish number {n} " + "x" * 30, dish_id=f"d{n}") for n in range(10)]
    register_api(aioclient_mock, meal_plan=dishes)
    await setup_integration(hass, config_entry)

    dinner = hass.states.get("sensor.home_dinner")
    assert len(dinner.state) == 255
    assert dinner.state.startswith("Dish number 0 ")
    assert dinner.state.endswith("…")
    assert len(dinner.attributes["dishes"]) == 10


async def test_set_meal_cooked_for_one_dish_uses_its_id(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    register_api(aioclient_mock, meal_plan=TWO_DISH_DINNER)
    aioclient_mock.post(f"{HOUSEHOLD_URL}/meal-plan/entries/d-carrots/cooked", json={"data": TWO_DISH_DINNER[1]})
    aioclient_mock.delete(f"{HOUSEHOLD_URL}/meal-plan/entries/d-chicken/cooked", json={"data": TWO_DISH_DINNER[0]})
    await setup_integration(hass, config_entry)

    await hass.services.async_call(
        DOMAIN, "set_meal_cooked", {"entity_id": "sensor.home_dinner", "dish": "d-carrots"}, blocking=True
    )
    await hass.services.async_call(
        DOMAIN,
        "set_meal_cooked",
        {"entity_id": "sensor.home_dinner", "slot": "dinner", "dish": "d-chicken", "cooked": False},
        blocking=True,
    )

    assert writes(aioclient_mock) == [
        ("POST", f"{HOUSEHOLD_URL}/meal-plan/entries/d-carrots/cooked", None),
        ("DELETE", f"{HOUSEHOLD_URL}/meal-plan/entries/d-chicken/cooked", None),
    ]


async def test_set_meal_cooked_for_the_only_dish_of_a_slot_uses_the_slot(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    """Homebears versions before several dishes per slot only know the slot route."""
    aioclient_mock.post(f"{HOUSEHOLD_URL}/meal-plan/2026-11-24/dinner/cooked", json={"data": MEAL_PLAN[1]})
    await setup_integration(hass, config_entry)

    await hass.services.async_call(
        DOMAIN, "set_meal_cooked", {"entity_id": "sensor.home_dinner", "dish": "m-2026-11-24-dinner"}, blocking=True
    )

    assert writes(aioclient_mock) == [("POST", f"{HOUSEHOLD_URL}/meal-plan/2026-11-24/dinner/cooked", None)]


async def test_set_meal_cooked_needs_a_slot_or_a_dish(
    hass: HomeAssistant, mock_api, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)

    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, "set_meal_cooked", {"entity_id": "sensor.home_dinner"}, blocking=True)


async def test_add_week_to_shopping_list_adds_what_is_worth_buying(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    aioclient_mock.post(
        f"{HOUSEHOLD_URL}/meal-plan/shopping-preview",
        json={
            "data": [
                preview_line("Tomatoes", "800 g"),
                preview_line("Salt", None, optional=True),
                preview_line("Pasta", "500 g", in_pantry=True),
            ]
        },
    )
    aioclient_mock.post(
        f"{HOUSEHOLD_URL}/meal-plan/shopping", status=201, json={"data": {"added": 1, "shopping_list_id": LIST_ID}}
    )
    await setup_integration(hass, config_entry)

    answer = await hass.services.async_call(
        DOMAIN,
        "add_week_to_shopping_list",
        {"entity_id": "todo.groceries", "week_start": "2026-11-30"},
        blocking=True,
        return_response=True,
    )

    assert answer == {"added": 1}
    assert writes(aioclient_mock) == [
        ("POST", f"{HOUSEHOLD_URL}/meal-plan/shopping-preview", {"from": "2026-11-30", "to": "2026-12-06"}),
        (
            "POST",
            f"{HOUSEHOLD_URL}/meal-plan/shopping",
            {
                "shopping_list_id": LIST_ID,
                "lines": [{"name": "Tomatoes", "quantity": "800 g", "note": "Lasagne"}],
                "from": "2026-11-30",
                "to": "2026-12-06",
            },
        ),
    ]


async def test_add_week_with_nothing_to_buy_adds_nothing(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    aioclient_mock.post(
        f"{HOUSEHOLD_URL}/meal-plan/shopping-preview", json={"data": [preview_line("Salt", None, optional=True)]}
    )
    await setup_integration(hass, config_entry)

    answer = await hass.services.async_call(
        DOMAIN, "add_week_to_shopping_list", {"entity_id": "todo.groceries"}, blocking=True, return_response=True
    )

    assert answer == {"added": 0}
    assert writes(aioclient_mock) == [("POST", f"{HOUSEHOLD_URL}/meal-plan/shopping-preview", {})]


async def test_add_week_with_a_request_id_gives_each_line_a_stable_id(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    aioclient_mock.post(
        f"{HOUSEHOLD_URL}/meal-plan/shopping-preview", json={"data": [preview_line("Tomatoes", "800 g")]}
    )
    aioclient_mock.post(
        f"{HOUSEHOLD_URL}/meal-plan/shopping", status=201, json={"data": {"added": 1, "shopping_list_id": LIST_ID}}
    )
    await setup_integration(hass, config_entry)

    for week in ({}, {}, {"week_start": "2026-11-30"}):
        await hass.services.async_call(
            DOMAIN,
            "add_week_to_shopping_list",
            {"entity_id": "todo.groceries", "request_id": "week-48", **week},
            blocking=True,
        )

    ids = [body["lines"][0]["id"] for method, url, body in writes(aioclient_mock) if url.endswith("/shopping")]
    assert len(ids) == 3
    assert ids[0] == ids[1]
    # The same request_id for another week is another request.
    assert ids[2] != ids[0]


async def test_add_week_needs_a_shopping_list(hass: HomeAssistant, mock_api, config_entry: MockConfigEntry) -> None:
    await setup_integration(hass, config_entry)

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "add_week_to_shopping_list", {"entity_id": "sensor.home_dinner"}, blocking=True
        )
