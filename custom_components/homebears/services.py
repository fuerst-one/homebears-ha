"""The homebears actions for shopping, chores, the pantry, meals, money and notifications."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .api import Json
from .const import DOMAIN, MEAL_SLOTS
from .coordinator import HomebearsConfigEntry, HomebearsCoordinator, Household
from .entity import pantry_device_id
from .errors import raise_for_homebears
from .money import to_minor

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
ATTR_HOUSEHOLD = "household"
ATTR_WEEK_START = "week_start"
ATTR_REQUEST_ID = "request_id"
ATTR_DATE = "date"
ATTR_SLOT = "slot"
ATTR_DISH = "dish"
ATTR_COOKED = "cooked"
ATTR_BILL = "bill"
ATTR_SPENT_ON = "spent_on"
ATTR_DESCRIPTION = "description"
ATTR_CURRENCY = "currency"
ATTR_PAID_BY = "paid_by"
ATTR_PAID_TO = "paid_to"
ATTR_SPLIT_WITH = "split_with"
ATTR_NOTE = "note"
ATTR_NOTIFICATION_ID = "notification_id"

PANTRY_LOCATIONS = ["pantry", "fridge", "freezer", "spices", "drinks", "household", "other"]
AMOUNT = vol.All(vol.Coerce(float), vol.Range(min=0, min_included=False, max=1_000_000))
STOCK = vol.All(vol.Coerce(float), vol.Range(min=0, max=1_000_000))
PANTRY_NAME = vol.All(cv.string, vol.Length(min=1, max=100))
# Homebears' own cap on an expense or settlement (ExpenseController::MAX_AMOUNT_MINOR is 10^10 minor units).
MONEY = vol.All(vol.Coerce(float), vol.Range(min=0, min_included=False, max=100_000_000))
REQUEST_ID = vol.All(cv.string, vol.Length(min=1, max=200))
# How many lines one request may add to a shopping list.
MAX_LINES = 100

ADD_SHOPPING_ITEM_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_id,
        vol.Required(ATTR_ITEM): vol.All(cv.string, vol.Length(min=1, max=255)),
        vol.Optional(ATTR_QUANTITY): vol.All(cv.string, vol.Length(max=255)),
        vol.Optional(ATTR_OP_ID): vol.All(cv.string, vol.Match(r"^[A-Za-z0-9._:-]{1,64}$")),
    }
)

CHORE_TARGET = {
    vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
    vol.Exclusive(ATTR_CHORE, "chore"): cv.string,
    vol.Exclusive(ATTR_OCCURRENCE_ID, "chore"): cv.string,
}
CHORE_SCHEMA = vol.All(vol.Schema(CHORE_TARGET), cv.has_at_least_one_key(ATTR_CHORE, ATTR_OCCURRENCE_ID))
COMPLETE_CHORE_SCHEMA = vol.All(
    vol.Schema({**CHORE_TARGET, vol.Optional(ATTR_CREDITED_USER_ID): cv.string}),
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


ADD_WEEK_TO_SHOPPING_LIST_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_id,
        vol.Optional(ATTR_HOUSEHOLD): cv.entity_id,
        vol.Optional(ATTR_WEEK_START): cv.date,
        vol.Optional(ATTR_REQUEST_ID): REQUEST_ID,
    }
)

ADD_LOW_STOCK_TO_SHOPPING_LIST_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ENTITY_ID): cv.entity_id, vol.Optional(ATTR_REQUEST_ID): REQUEST_ID}
)

SET_MEAL_COOKED_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
            vol.Optional(ATTR_SLOT): vol.In(MEAL_SLOTS),
            vol.Optional(ATTR_DATE): cv.date,
            vol.Optional(ATTR_DISH): vol.All(cv.string, vol.Length(min=1, max=100)),
            vol.Optional(ATTR_COOKED, default=True): cv.boolean,
        }
    ),
    cv.has_at_least_one_key(ATTR_SLOT, ATTR_DISH),
)

BOOK_BILL_DUE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
        vol.Required(ATTR_BILL): cv.string,
        vol.Optional(ATTR_AMOUNT): MONEY,
        vol.Optional(ATTR_SPENT_ON): cv.date,
        vol.Optional(ATTR_REQUEST_ID): REQUEST_ID,
    }
)

SKIP_BILL_DUE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
        vol.Required(ATTR_BILL): cv.string,
        vol.Optional(ATTR_REQUEST_ID): REQUEST_ID,
    }
)

RECORD_EXPENSE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
        vol.Required(ATTR_DESCRIPTION): vol.All(cv.string, vol.Length(min=1, max=255)),
        vol.Required(ATTR_AMOUNT): MONEY,
        vol.Optional(ATTR_CURRENCY): vol.All(cv.string, vol.Upper, vol.Match(r"^[A-Z]{3}$")),
        vol.Required(ATTR_PAID_BY): cv.string,
        vol.Optional(ATTR_SPLIT_WITH): vol.All(cv.ensure_list, [cv.string], vol.Length(min=1)),
        vol.Optional(ATTR_SPENT_ON): cv.date,
        vol.Optional(ATTR_REQUEST_ID): REQUEST_ID,
    }
)

RECORD_SETTLEMENT_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
        vol.Required(ATTR_PAID_BY): cv.string,
        vol.Required(ATTR_PAID_TO): cv.string,
        vol.Required(ATTR_AMOUNT): MONEY,
        vol.Optional(ATTR_NOTE): vol.All(cv.string, vol.Length(max=255)),
        vol.Optional(ATTR_REQUEST_ID): REQUEST_ID,
    }
)

MARK_NOTIFICATIONS_READ_SCHEMA = vol.Schema(
    {vol.Optional(ATTR_ENTITY_ID): cv.entity_id, vol.Optional(ATTR_NOTIFICATION_ID): cv.string}
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    async def add_shopping_item(call: ServiceCall) -> None:
        coordinator, list_id = _shopping_list_for(hass, call.data[ATTR_ENTITY_ID])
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

    async def skip_chore(call: ServiceCall) -> ServiceResponse:
        coordinator, household = _household_for(hass, call.data.get(ATTR_ENTITY_ID))
        async with raise_for_homebears():
            occurrence_id = await _occurrence_id(coordinator, household, call.data)
            await coordinator.client.skip_occurrence(coordinator.circle_id, household.id, occurrence_id)
        await coordinator.async_request_refresh()
        return {"skipped": True, "occurrence_id": occurrence_id}

    async def claim_chore(call: ServiceCall) -> ServiceResponse:
        coordinator, household = _household_for(hass, call.data.get(ATTR_ENTITY_ID))
        async with raise_for_homebears():
            occurrence_id = await _occurrence_id(coordinator, household, call.data)
            await coordinator.client.claim_occurrence(coordinator.circle_id, household.id, occurrence_id)
        await coordinator.async_request_refresh()
        return {"claimed": True, "occurrence_id": occurrence_id}

    async def add_low_stock_to_shopping_list(call: ServiceCall) -> ServiceResponse:
        coordinator, list_id = _shopping_list_for(hass, call.data[ATTR_ENTITY_ID])
        async with raise_for_homebears():
            result = await coordinator.client.add_low_stock_to_shopping(
                coordinator.circle_id, list_id, _idempotency_key(call, coordinator)
            )
        await coordinator.async_request_refresh()
        return {"added": result.get("added", 0)}

    async def add_week_to_shopping_list(call: ServiceCall) -> ServiceResponse:
        coordinator, list_id = _shopping_list_for(hass, call.data[ATTR_ENTITY_ID])
        household = _household_in(hass, coordinator, call.data.get(ATTR_HOUSEHOLD))
        week: Json = {}
        if start := call.data.get(ATTR_WEEK_START):
            week = {"from": start.isoformat(), "to": (start + timedelta(days=6)).isoformat()}
        client, circle_id = coordinator.client, coordinator.circle_id
        added = 0
        async with raise_for_homebears():
            preview = await client.preview_week_shopping(circle_id, household.id, week)
            # Without a week_start the API takes this week.
            request = f"{list_id}:{household.id}:{week.get('from') or household.week_start.isoformat()}"
            # As the app does: what is optional (to taste) or already in the pantry starts unticked.
            lines = [
                _shopping_line(line, request, call.data.get(ATTR_REQUEST_ID))
                for line in preview
                if not line.get("optional") and not line.get("in_pantry")
            ]
            for chunk in range(0, len(lines), MAX_LINES):
                result = await client.add_week_shopping(
                    circle_id, household.id, list_id, lines[chunk : chunk + MAX_LINES], week
                )
                added += result.get("added", 0)
        if added:
            await coordinator.async_request_refresh()
        return {"added": added}

    async def set_meal_cooked(call: ServiceCall) -> None:
        coordinator, household = _household_for(hass, call.data.get(ATTR_ENTITY_ID))
        cooked = call.data[ATTR_COOKED]
        dish = call.data.get(ATTR_DISH)
        # Homebears versions before several dishes per slot only have the slot route, so the dish route is only
        # taken for a dish that shares its slot (or one this integration hasn't seen).
        lone = household.lone_dish_slot(dish) if dish else None
        async with raise_for_homebears():
            if dish and lone is None:
                await coordinator.client.set_dish_cooked(coordinator.circle_id, household.id, dish, cooked)
            else:
                day, slot = lone or (call.data.get(ATTR_DATE) or household.today, call.data[ATTR_SLOT])
                await coordinator.client.set_meal_cooked(coordinator.circle_id, household.id, day, slot, cooked)
        await coordinator.async_request_refresh()

    async def book_bill_due(call: ServiceCall) -> None:
        coordinator = _coordinator_for(hass, call.data.get(ATTR_ENTITY_ID))
        async with raise_for_homebears():
            due = await _bill_due(coordinator, call.data[ATTR_BILL])
            changes: Json = {}
            if ATTR_AMOUNT in call.data:
                changes["amount_minor"] = to_minor(call.data[ATTR_AMOUNT], due.get("currency") or "")
            if ATTR_SPENT_ON in call.data:
                changes["spent_on"] = call.data[ATTR_SPENT_ON].isoformat()
            await coordinator.client.book_bill_due(
                coordinator.circle_id, due["id"], changes, _idempotency_key(call, coordinator)
            )
        await coordinator.async_request_money_refresh()

    async def skip_bill_due(call: ServiceCall) -> None:
        coordinator = _coordinator_for(hass, call.data.get(ATTR_ENTITY_ID))
        async with raise_for_homebears():
            due = await _bill_due(coordinator, call.data[ATTR_BILL])
            await coordinator.client.skip_bill_due(
                coordinator.circle_id, due["id"], _idempotency_key(call, coordinator)
            )
        await coordinator.async_request_money_refresh()

    async def record_expense(call: ServiceCall) -> ServiceResponse:
        coordinator = _coordinator_for(hass, call.data.get(ATTR_ENTITY_ID))
        async with raise_for_homebears():
            members = await _members(coordinator)
            currency = call.data.get(ATTR_CURRENCY) or await _main_currency(coordinator)
            participants = call.data.get(ATTR_SPLIT_WITH) or [m["user_id"] for m in members]
            expense: Json = {
                "description": call.data[ATTR_DESCRIPTION],
                "amount_minor": to_minor(call.data[ATTR_AMOUNT], currency),
                **({"currency": call.data[ATTR_CURRENCY]} if ATTR_CURRENCY in call.data else {}),
                "spent_on": (call.data.get(ATTR_SPENT_ON) or dt_util.now().date()).isoformat(),
                "paid_by_user_id": _member_id(members, call.data[ATTR_PAID_BY]),
                "split_method": "equal",
                "participants": [{"user_id": _member_id(members, who)} for who in participants],
            }
            result = await coordinator.client.record_expense(
                coordinator.circle_id, expense, _idempotency_key(call, coordinator)
            )
        await coordinator.async_request_money_refresh()
        return {"expense_id": result.get("id")}

    async def record_settlement(call: ServiceCall) -> ServiceResponse:
        coordinator = _coordinator_for(hass, call.data.get(ATTR_ENTITY_ID))
        async with raise_for_homebears():
            members = await _members(coordinator)
            settlement: Json = {
                "from_user_id": _member_id(members, call.data[ATTR_PAID_BY]),
                "to_user_id": _member_id(members, call.data[ATTR_PAID_TO]),
                # Settlements are always in the circle's main currency.
                "amount_minor": to_minor(call.data[ATTR_AMOUNT], await _main_currency(coordinator)),
                **({"note": call.data[ATTR_NOTE]} if call.data.get(ATTR_NOTE) else {}),
            }
            result = await coordinator.client.record_settlement(
                coordinator.circle_id, settlement, _idempotency_key(call, coordinator)
            )
        await coordinator.async_request_money_refresh()
        return {"settlement_id": result.get("id")}

    async def mark_notifications_read(call: ServiceCall) -> None:
        coordinator = _coordinator_for(hass, call.data.get(ATTR_ENTITY_ID))
        async with raise_for_homebears():
            await coordinator.client.mark_notifications_read(
                coordinator.circle_id, call.data.get(ATTR_NOTIFICATION_ID) or None
            )
        await coordinator.async_request_refresh()

    optional = SupportsResponse.OPTIONAL
    hass.services.async_register(DOMAIN, "add_shopping_item", add_shopping_item, ADD_SHOPPING_ITEM_SCHEMA)
    hass.services.async_register(
        DOMAIN, "complete_chore", complete_chore, COMPLETE_CHORE_SCHEMA, supports_response=optional
    )
    hass.services.async_register(DOMAIN, "skip_chore", skip_chore, CHORE_SCHEMA, supports_response=optional)
    hass.services.async_register(DOMAIN, "claim_chore", claim_chore, CHORE_SCHEMA, supports_response=optional)
    hass.services.async_register(DOMAIN, "add_pantry_item", add_pantry_item, ADD_PANTRY_ITEM_SCHEMA)
    hass.services.async_register(DOMAIN, "consume_pantry_item", consume_pantry_item, CONSUME_PANTRY_ITEM_SCHEMA)
    hass.services.async_register(DOMAIN, "restock_pantry_item", restock_pantry_item, RESTOCK_PANTRY_ITEM_SCHEMA)
    hass.services.async_register(
        DOMAIN,
        "add_low_stock_to_shopping_list",
        add_low_stock_to_shopping_list,
        ADD_LOW_STOCK_TO_SHOPPING_LIST_SCHEMA,
        supports_response=optional,
    )
    hass.services.async_register(
        DOMAIN,
        "add_week_to_shopping_list",
        add_week_to_shopping_list,
        ADD_WEEK_TO_SHOPPING_LIST_SCHEMA,
        supports_response=optional,
    )
    hass.services.async_register(DOMAIN, "set_meal_cooked", set_meal_cooked, SET_MEAL_COOKED_SCHEMA)
    hass.services.async_register(DOMAIN, "book_bill_due", book_bill_due, BOOK_BILL_DUE_SCHEMA)
    hass.services.async_register(DOMAIN, "skip_bill_due", skip_bill_due, SKIP_BILL_DUE_SCHEMA)
    hass.services.async_register(
        DOMAIN, "record_expense", record_expense, RECORD_EXPENSE_SCHEMA, supports_response=optional
    )
    hass.services.async_register(
        DOMAIN, "record_settlement", record_settlement, RECORD_SETTLEMENT_SCHEMA, supports_response=optional
    )
    hass.services.async_register(
        DOMAIN, "mark_notifications_read", mark_notifications_read, MARK_NOTIFICATIONS_READ_SCHEMA
    )


async def _complete_by_chore(
    coordinator: HomebearsCoordinator, household: Household, wanted: str, credited: str | None
) -> str | None:
    """Completes the chore and returns the occurrence it ticked off (None for an on-demand chore)."""
    client, circle_id = coordinator.client, coordinator.circle_id
    matches = await _chores_named(coordinator, household, wanted)
    if on_demand := next((c for c in matches if c.get("on_demand")), None):
        await client.complete_on_demand_chore(circle_id, household.id, on_demand["id"], credited)
        return None
    occurrence_id = await _open_today(coordinator, household, matches, wanted)
    await client.complete_occurrence(circle_id, household.id, occurrence_id, credited)
    return occurrence_id


async def _occurrence_id(coordinator: HomebearsCoordinator, household: Household, data: dict[str, Any]) -> str:
    """The occurrence given, or today's open one of the chore named; an on-demand chore has none to skip or claim."""
    if occurrence_id := data.get(ATTR_OCCURRENCE_ID):
        return occurrence_id
    matches = await _chores_named(coordinator, household, data[ATTR_CHORE])
    scheduled = [c for c in matches if not c.get("on_demand")]
    return await _open_today(coordinator, household, scheduled, data[ATTR_CHORE])


async def _chores_named(coordinator: HomebearsCoordinator, household: Household, wanted: str) -> list[Json]:
    chores = await coordinator.client.get_chores(coordinator.circle_id, household.id)
    if matches := _by_id_or_name(chores, wanted, ("id",), "name"):
        return matches
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="chore_not_found",
        translation_placeholders={"chore": wanted, "household": household.name},
    )


async def _open_today(coordinator: HomebearsCoordinator, household: Household, chores: list[Json], wanted: str) -> str:
    # Fetched fresh rather than from the last poll: someone may have ticked it off in the app since. Several
    # chores may share a name (one per room), so any of them that is open today will do.
    today = household.today
    open_today = await coordinator.client.get_open_occurrences(coordinator.circle_id, household.id, today, today)
    ids = {c["id"] for c in chores}
    occurrence = next((o for o in open_today if o.get("cleaning_task_id") in ids), None)
    if occurrence is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="chore_not_open_today",
            translation_placeholders={
                "chore": chores[0].get("name") if chores else wanted,
                "household": household.name,
            },
        )
    return occurrence["id"]


def _shopping_line(line: Json, request: str, request_id: str | None) -> Json:
    shopping_line: Json = {"name": line["name"], "quantity": line.get("quantity_text"), "note": line.get("note")}
    if request_id:
        # An id per line instead of an Idempotency-Key: a retry adds only the lines not on the list yet, even when
        # the plan changed in between (the same key with another body would be refused).
        key = f"homebears-ha:add_week_to_shopping_list:{request}:{request_id}:{line.get('key') or line['name']}"
        shopping_line = {"id": str(uuid.uuid5(uuid.NAMESPACE_URL, key)), **shopping_line}
    return shopping_line


def _idempotency_key(call: ServiceCall, coordinator: HomebearsCoordinator) -> str | None:
    """The request_id as an Idempotency-Key of its own per action and circle: the API scopes keys to the API key, and
    refuses one reused with another request."""
    if not (request_id := call.data.get(ATTR_REQUEST_ID)):
        return None
    key = f"homebears-ha:{call.service}:{coordinator.circle_id}:{request_id}"
    return str(uuid.uuid5(uuid.NAMESPACE_URL, key))


def _by_id_or_name(rows: list[Json], wanted: str, id_keys: tuple[str, ...], name_key: str) -> list[Json]:
    """The rows with that id, else those of that name, ignoring case and surrounding spaces."""
    wanted = wanted.strip()
    if by_id := [row for row in rows if any(row.get(key) == wanted for key in id_keys)]:
        return by_id
    return [row for row in rows if (row.get(name_key) or "").strip().casefold() == wanted.casefold()]


async def _bill_due(coordinator: HomebearsCoordinator, wanted: str) -> Json:
    """A pending due by its id, or the only one of a bill given by id or name. Fetched fresh: the sensor's list is
    read only every few minutes."""
    dues = await coordinator.client.get_bill_dues(coordinator.circle_id)
    matches = _by_id_or_name(dues, wanted, ("id", "bill_id"), "title")
    if not matches:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="bill_due_not_found", translation_placeholders={"bill": wanted}
        )
    if len(matches) > 1:
        # Booking one month's rent for another would be wrong in a way nobody notices.
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="bill_due_ambiguous",
            translation_placeholders={
                "bill": wanted,
                "dues": ", ".join(f"{d['id']} ({d.get('due_on')})" for d in matches),
            },
        )
    return matches[0]


async def _members(coordinator: HomebearsCoordinator) -> list[Json]:
    # Polled while chores or bills need them; a key that may not read money does not poll them without a household.
    if coordinator.data.members is not None:
        return coordinator.data.members
    return await coordinator.client.get_members(coordinator.circle_id)


def _member_id(members: list[Json], wanted: str) -> str:
    matches = _by_id_or_name(members, wanted, ("user_id",), "name")
    if len(matches) != 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="member_not_found" if not matches else "member_ambiguous",
            translation_placeholders={"member": wanted},
        )
    return matches[0]["user_id"]


async def _main_currency(coordinator: HomebearsCoordinator) -> str:
    balance = coordinator.data.balance
    currency = (balance or {}).get("currency")
    if not currency:
        currency = (await coordinator.client.get_circle(coordinator.circle_id)).get("currency")
    if not currency:
        # Without it an amount cannot be put in minor units.
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="currency_unknown")
    return currency


def _entity_of(hass: HomeAssistant, entity_id: str, error_key: str) -> tuple[HomebearsCoordinator, er.RegistryEntry]:
    """The loaded entry one of this integration's entities belongs to, with the entity's registry entry."""
    entity = er.async_get(hass).async_get(entity_id)
    loaded = {e.entry_id: e for e in _loaded_entries(hass)}
    if entity is None or entity.platform != DOMAIN or entity.config_entry_id not in loaded:
        raise _not_one_of_ours(error_key, entity_id)
    return loaded[entity.config_entry_id].runtime_data, entity


def _not_one_of_ours(error_key: str, entity_id: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN, translation_key=error_key, translation_placeholders={"entity_id": entity_id}
    )


def _only[T](candidates: list[T], error_key: str) -> T:
    """What an action means when no entity is given: the only candidate there is."""
    if len(candidates) != 1:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key=error_key)
    return candidates[0]


def _coordinator_for(hass: HomeAssistant, entity_id: str | None) -> HomebearsCoordinator:
    """The entry any of its entities belongs to; the only loaded one when no entity is given."""
    if entity_id is None:
        return _only([e.runtime_data for e in _loaded_entries(hass)], "circle_required")
    return _entity_of(hass, entity_id, "not_a_homebears_entity")[0]


def _household_for(hass: HomeAssistant, entity_id: str | None) -> tuple[HomebearsCoordinator, Household]:
    """The household one of its entities belongs to (its chores, meals or pantry); the only one when none is given."""
    if entity_id is None:
        return _only(
            [(e.runtime_data, h) for e in _loaded_entries(hass) for h in e.runtime_data.data.households.values()],
            "household_required",
        )
    coordinator, entity = _entity_of(hass, entity_id, "not_a_homebears_household")
    return coordinator, _household_of(coordinator, entity)


def _household_in(hass: HomeAssistant, coordinator: HomebearsCoordinator, entity_id: str | None) -> Household:
    """Within one entry: the household of the entity given, else the entry's only household."""
    if entity_id is None:
        return _only(list(coordinator.data.households.values()), "household_required")
    owner, entity = _entity_of(hass, entity_id, "not_a_homebears_household")
    if owner is not coordinator:
        raise _not_one_of_ours("not_a_homebears_household", entity_id)
    return _household_of(coordinator, entity)


def _household_of(coordinator: HomebearsCoordinator, entity: er.RegistryEntry) -> Household:
    # Household entities' unique ids: `{household_id}_…`.
    for household_id, household in coordinator.data.households.items():
        if entity.unique_id.startswith(f"{household_id}_"):
            return household
    raise _not_one_of_ours("not_a_homebears_household", entity.entity_id)


def _pantry_for(hass: HomeAssistant, entity_id: str | None) -> tuple[HomebearsCoordinator, str | None]:
    """
    The coordinator whose pantry one of its pantry sensors shows, and the household when it is a household's
    pantry sensor (None: the circle's, where new items are shared). The only pantry when no entity is given.
    """
    if entity_id is None:
        pantries = [e.runtime_data for e in _loaded_entries(hass) if e.runtime_data.data.pantry is not None]
        return _only(pantries, "pantry_required"), None
    coordinator, entity = _entity_of(hass, entity_id, "not_a_homebears_pantry")
    if coordinator.data.pantry is not None:
        if entity.unique_id.startswith(pantry_device_id(coordinator.circle_id) + "_"):
            return coordinator, None
        for household_id in coordinator.data.households:
            # Household pantry sensors' unique ids: `{household_id}_pantry_…`.
            if entity.unique_id.startswith(f"{household_id}_pantry_"):
                return coordinator, household_id
    raise _not_one_of_ours("not_a_homebears_pantry", entity_id)


def _pantry_item_id(coordinator: HomebearsCoordinator, wanted: str, household_id: str | None = None) -> str:
    """
    By id or by name, ignoring case; the app matches spellings ("Milch" = "milk") only when adding. Within a
    household its own item comes before a shared one of the same name; the circle's pantry means the shared one,
    else the one household's that has it, and never guesses between several households.
    """
    named = _by_id_or_name(coordinator.data.pantry_at(household_id), wanted, ("id",), "name")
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


def _shopping_list_for(hass: HomeAssistant, entity_id: str) -> tuple[HomebearsCoordinator, str]:
    """The coordinator and list id behind one of this integration's shopping-list to-do entities."""
    coordinator, entity = _entity_of(hass, entity_id, "not_a_homebears_list")
    # A shopping list's to-do entity has the list id as its unique id.
    if entity.domain != "todo" or entity.unique_id not in coordinator.data.shopping_lists:
        raise _not_one_of_ours("not_a_homebears_list", entity_id)
    return coordinator, entity.unique_id


def _loaded_entries(hass: HomeAssistant) -> list[HomebearsConfigEntry]:
    return [entry for entry in hass.config_entries.async_entries(DOMAIN) if entry.state is ConfigEntryState.LOADED]
