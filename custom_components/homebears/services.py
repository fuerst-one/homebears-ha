"""The homebears actions: add_shopping_item, complete_chore and the pantry's add, consume and restock."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .api import Json
from .const import CHORES_OPEN_TODAY, CHORES_OVERDUE, CHORES_THIS_WEEK, DOMAIN
from .coordinator import HomebearsConfigEntry, HomebearsCoordinator, Household
from .entity import pantry_device_id
from .errors import raise_for_homebears

ATTR_ITEM = "item"
ATTR_QUANTITY = "quantity"
ATTR_OP_ID = "op_id"
ATTR_CHORE = "chore"
ATTR_OCCURRENCE_ID = "occurrence_id"
ATTR_CREDITED_USER_ID = "credited_user_id"
ATTR_AMOUNT = "amount"
ATTR_UNIT = "unit"
ATTR_LOW_THRESHOLD = "low_threshold"
ATTR_LOCATION = "location"
ATTR_BEST_BEFORE = "best_before"

PANTRY_LOCATIONS = ["pantry", "fridge", "freezer", "spices", "drinks", "household", "other"]
AMOUNT = vol.All(vol.Coerce(float), vol.Range(min=0, min_included=False, max=1_000_000))
STOCK = vol.All(vol.Coerce(float), vol.Range(min=0, max=1_000_000))
PANTRY_NAME = vol.All(cv.string, vol.Length(min=1, max=100))

CHORES_SENSOR_SUFFIXES = tuple(f"_{key}" for key in (CHORES_OPEN_TODAY, CHORES_THIS_WEEK, CHORES_OVERDUE))

ADD_SHOPPING_ITEM_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_id,
        vol.Required(ATTR_ITEM): vol.All(cv.string, vol.Length(min=1, max=255)),
        vol.Optional(ATTR_QUANTITY): vol.All(cv.string, vol.Length(max=255)),
        vol.Optional(ATTR_OP_ID): vol.All(cv.string, vol.Match(r"^[A-Za-z0-9._:-]{1,64}$")),
    }
)

COMPLETE_CHORE_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
            vol.Exclusive(ATTR_CHORE, "chore"): cv.string,
            vol.Exclusive(ATTR_OCCURRENCE_ID, "chore"): cv.string,
            vol.Optional(ATTR_CREDITED_USER_ID): cv.string,
        }
    ),
    cv.has_at_least_one_key(ATTR_CHORE, ATTR_OCCURRENCE_ID),
)


ADD_PANTRY_ITEM_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
        vol.Required(ATTR_ITEM): PANTRY_NAME,
        vol.Optional(ATTR_QUANTITY): STOCK,
        vol.Optional(ATTR_UNIT): vol.All(cv.string, vol.Length(max=32)),
        vol.Optional(ATTR_LOW_THRESHOLD): STOCK,
        vol.Optional(ATTR_LOCATION): vol.In(PANTRY_LOCATIONS),
        vol.Optional(ATTR_BEST_BEFORE): cv.date,
    }
)

CONSUME_PANTRY_ITEM_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
        vol.Required(ATTR_ITEM): PANTRY_NAME,
        vol.Optional(ATTR_AMOUNT): AMOUNT,
    }
)

RESTOCK_PANTRY_ITEM_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
        vol.Required(ATTR_ITEM): PANTRY_NAME,
        vol.Exclusive(ATTR_AMOUNT, "stock"): AMOUNT,
        vol.Exclusive(ATTR_QUANTITY, "stock"): STOCK,
    }
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    async def add_shopping_item(call: ServiceCall) -> None:
        coordinator, list_id = _resolve(hass, call.data[ATTR_ENTITY_ID], "todo", ("",), "not_a_homebears_list")
        async with raise_for_homebears():
            await coordinator.client.add_item(
                coordinator.circle_id,
                list_id,
                call.data[ATTR_ITEM],
                quantity=call.data.get(ATTR_QUANTITY) or None,
                op_id=call.data.get(ATTR_OP_ID) or None,
            )
        await coordinator.async_request_refresh()

    async def complete_chore(call: ServiceCall) -> ServiceResponse:
        coordinator, household = _household_for(hass, call.data.get(ATTR_ENTITY_ID))
        credited = call.data.get(ATTR_CREDITED_USER_ID) or None
        client, circle_id = coordinator.client, coordinator.circle_id
        async with raise_for_homebears():
            if occurrence_id := call.data.get(ATTR_OCCURRENCE_ID):
                await client.complete_occurrence(circle_id, household.id, occurrence_id, credited)
            else:
                occurrence_id = await _complete_by_chore(coordinator, household, call.data[ATTR_CHORE], credited)
        await coordinator.async_request_refresh()
        # Scripts call this with continue_on_error; a response is how they tell success from a failure.
        return {"completed": True, "occurrence_id": occurrence_id}

    async def add_pantry_item(call: ServiceCall) -> None:
        coordinator, household_id = _pantry_for(hass, call.data.get(ATTR_ENTITY_ID))
        stock: Json = {"household_id": household_id} if household_id else {}
        stock |= {
            key: call.data[key]
            for key in (ATTR_QUANTITY, ATTR_UNIT, ATTR_LOW_THRESHOLD, ATTR_LOCATION)
            if key in call.data
        }
        if ATTR_BEST_BEFORE in call.data:
            stock[ATTR_BEST_BEFORE] = call.data[ATTR_BEST_BEFORE].isoformat()
        async with raise_for_homebears():
            await coordinator.client.add_pantry_item(coordinator.circle_id, call.data[ATTR_ITEM], stock)
        await coordinator.async_request_refresh()

    async def consume_pantry_item(call: ServiceCall) -> None:
        coordinator, household_id = _pantry_for(hass, call.data.get(ATTR_ENTITY_ID))
        item_id = _pantry_item_id(coordinator, call.data[ATTR_ITEM], household_id)
        async with raise_for_homebears():
            await coordinator.client.consume_pantry_item(coordinator.circle_id, item_id, call.data.get(ATTR_AMOUNT))
        await coordinator.async_request_refresh()

    async def restock_pantry_item(call: ServiceCall) -> None:
        coordinator, household_id = _pantry_for(hass, call.data.get(ATTR_ENTITY_ID))
        item_id = _pantry_item_id(coordinator, call.data[ATTR_ITEM], household_id)
        async with raise_for_homebears():
            await coordinator.client.restock_pantry_item(
                coordinator.circle_id, item_id, call.data.get(ATTR_AMOUNT), call.data.get(ATTR_QUANTITY)
            )
        await coordinator.async_request_refresh()

    hass.services.async_register(DOMAIN, "add_shopping_item", add_shopping_item, ADD_SHOPPING_ITEM_SCHEMA)
    hass.services.async_register(
        DOMAIN, "complete_chore", complete_chore, COMPLETE_CHORE_SCHEMA, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(DOMAIN, "add_pantry_item", add_pantry_item, ADD_PANTRY_ITEM_SCHEMA)
    hass.services.async_register(DOMAIN, "consume_pantry_item", consume_pantry_item, CONSUME_PANTRY_ITEM_SCHEMA)
    hass.services.async_register(DOMAIN, "restock_pantry_item", restock_pantry_item, RESTOCK_PANTRY_ITEM_SCHEMA)


async def _complete_by_chore(
    coordinator: HomebearsCoordinator, household: Household, wanted: str, credited: str | None
) -> str | None:
    """Completes the chore and returns the occurrence it ticked off (None for an on-demand chore)."""
    client, circle_id = coordinator.client, coordinator.circle_id
    chores = await client.get_chores(circle_id, household.id)
    by_id = [c for c in chores if c.get("id") == wanted]
    matches = by_id or [c for c in chores if (c.get("name") or "").casefold() == wanted.casefold()]
    if not matches:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="chore_not_found",
            translation_placeholders={"chore": wanted, "household": household.name},
        )
    if on_demand := next((c for c in matches if c.get("on_demand")), None):
        await client.complete_on_demand_chore(circle_id, household.id, on_demand["id"], credited)
        return None

    # Fetched fresh rather than from the last poll: someone may have ticked it off in the app since. Several
    # chores may share a name (one per room), so any of them that is open today will do.
    today = household.today
    open_today = await client.get_open_occurrences(circle_id, household.id, today, today)
    ids = {c["id"] for c in matches}
    occurrence = next((o for o in open_today if o.get("cleaning_task_id") in ids), None)
    if occurrence is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="chore_not_open_today",
            translation_placeholders={"chore": matches[0].get("name") or wanted, "household": household.name},
        )
    await client.complete_occurrence(circle_id, household.id, occurrence["id"], credited)
    return occurrence["id"]


def _household_for(hass: HomeAssistant, entity_id: str | None) -> tuple[HomebearsCoordinator, Household]:
    if entity_id is not None:
        coordinator, household_id = _resolve(
            hass, entity_id, "sensor", CHORES_SENSOR_SUFFIXES, "not_a_homebears_household"
        )
        return coordinator, coordinator.data.households[household_id]

    candidates = [
        (entry.runtime_data, household)
        for entry in _loaded_entries(hass)
        for household in entry.runtime_data.data.households.values()
    ]
    if len(candidates) != 1:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="household_required")
    return candidates[0]


def _pantry_for(hass: HomeAssistant, entity_id: str | None) -> tuple[HomebearsCoordinator, str | None]:
    """
    The coordinator whose pantry one of its pantry sensors shows, and the household when it is a household's
    pantry sensor (None: the circle's, where new items are shared). The only pantry when no entity is given.
    """
    loaded = {e.entry_id: e for e in _loaded_entries(hass) if e.runtime_data.data.pantry is not None}
    if entity_id is None:
        if len(loaded) != 1:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="pantry_required")
        return next(iter(loaded.values())).runtime_data, None
    entry = er.async_get(hass).async_get(entity_id)
    coordinator = loaded[entry.config_entry_id].runtime_data if entry and entry.config_entry_id in loaded else None
    if coordinator is not None and entry is not None and entry.platform == DOMAIN:
        if entry.unique_id.startswith(pantry_device_id(coordinator.circle_id) + "_"):
            return coordinator, None
        for household_id in coordinator.data.households:
            # Household pantry sensors' unique ids: `{household_id}_pantry_…`.
            if entry.unique_id.startswith(f"{household_id}_pantry_"):
                return coordinator, household_id
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="not_a_homebears_pantry",
        translation_placeholders={"entity_id": entity_id},
    )


def _pantry_item_id(coordinator: HomebearsCoordinator, wanted: str, household_id: str | None = None) -> str:
    """
    By id or by name, ignoring case; the app matches spellings ("Milch" = "milk") only when adding. Within a
    household its own item comes before a shared one of the same name; the circle's pantry means the shared one,
    else the one household's that has it, and never guesses between several households.
    """
    items = coordinator.data.pantry_at(household_id)
    by_id = [item for item in items if item.get("id") == wanted]
    named = by_id or [i for i in items if (i.get("name") or "").casefold() == wanted.strip().casefold()]
    own = [i for i in named if i.get("household_id") is not None]
    shared = [i for i in named if i.get("household_id") is None]
    if household_id is not None:
        candidates = own or shared
    else:
        candidates = shared or own
        if not shared and len(own) > 1:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="pantry_item_ambiguous",
                translation_placeholders={"item": wanted},
            )
    if not candidates:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="pantry_item_not_found",
            translation_placeholders={"item": wanted},
        )
    return candidates[0]["id"]


def _resolve(
    hass: HomeAssistant, entity_id: str, domain: str, suffixes: tuple[str, ...], error_key: str
) -> tuple[HomebearsCoordinator, str]:
    """The coordinator and the Homebears id behind one of this integration's entities, by unique id suffix."""
    entry = er.async_get(hass).async_get(entity_id)
    loaded = {e.entry_id: e for e in _loaded_entries(hass)}
    suffix = next((s for s in suffixes if entry is not None and entry.unique_id.endswith(s)), None)
    if (
        entry is None
        or entry.platform != DOMAIN
        or entry.domain != domain
        or suffix is None
        or entry.config_entry_id not in loaded
    ):
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key=error_key, translation_placeholders={"entity_id": entity_id}
        )
    coordinator = loaded[entry.config_entry_id].runtime_data
    homebears_id = entry.unique_id.removesuffix(suffix)
    known = coordinator.data.shopping_lists if domain == "todo" else coordinator.data.households
    if homebears_id not in known:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key=error_key, translation_placeholders={"entity_id": entity_id}
        )
    return coordinator, homebears_id


def _loaded_entries(hass: HomeAssistant) -> list[HomebearsConfigEntry]:
    return [entry for entry in hass.config_entries.async_entries(DOMAIN) if entry.state is ConfigEntryState.LOADED]
