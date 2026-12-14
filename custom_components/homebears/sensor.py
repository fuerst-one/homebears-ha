"""Open-items sensor per shopping list; open chores today, this week and overdue and today's meals per household;
the circle's members, next bill due, balance and unread notifications; and pantry stock sensors for the circle and
each household (its own and the shared items)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import MAX_LENGTH_STATE_STATE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Json
from .const import (
    CHORES_OPEN_TODAY,
    CHORES_OVERDUE,
    CHORES_THIS_WEEK,
    MEAL_SLOTS,
    MEMBERS,
    MY_BALANCE,
    NEXT_BILL_DUE,
    OPEN_ITEMS,
    PANTRY_EXPIRING,
    PANTRY_ITEMS,
    PANTRY_LOW_STOCK,
    UNREAD_NOTIFICATIONS,
)
from .coordinator import HomebearsConfigEntry, HomebearsCoordinator, Household, ShoppingList
from .entity import CircleEntity, HouseholdEntity, PantryEntity, ShoppingListEntity
from .money import from_minor

# Recent unread notifications in the attributes; the state counts them all.
NOTIFICATIONS_SHOWN = 5

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: HomebearsConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    data = entry.runtime_data.data
    async_add_entities(
        [
            *(OpenItemsSensor(entry.runtime_data, shopping_list) for shopping_list in data.shopping_lists.values()),
            *(
                sensor(entry.runtime_data, household)
                for household in data.households.values()
                for sensor in (ChoresOpenTodaySensor, ChoresThisWeekSensor, ChoresOverdueSensor)
            ),
            *(
                MealSensor(entry.runtime_data, household, slot)
                for household in data.households.values()
                for slot in MEAL_SLOTS
            ),
            *([MembersSensor(entry.runtime_data)] if data.households else []),
            # Even when the key may not read them yet: they fill in once it gets the scopes in the app.
            NextBillDueSensor(entry.runtime_data),
            MyBalanceSensor(entry.runtime_data),
            UnreadNotificationsSensor(entry.runtime_data),
            *(
                sensor(entry.runtime_data)
                for sensor in (PantryLowStockSensor, PantryExpiringSensor, PantryItemsSensor)
                if data.pantry is not None
            ),
            *(
                sensor(entry.runtime_data, household)
                for household in data.households.values()
                for sensor in (HouseholdPantryLowStockSensor, HouseholdPantryExpiringSensor, HouseholdPantryItemsSensor)
                if data.pantry is not None
            ),
        ]
    )


class OpenItemsSensor(ShoppingListEntity, SensorEntity):
    _attr_translation_key = OPEN_ITEMS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: HomebearsCoordinator, shopping_list: ShoppingList) -> None:
        super().__init__(coordinator, shopping_list, OPEN_ITEMS)

    @property
    def native_value(self) -> int:
        return self.shopping_list.open_count

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "name": self.shopping_list.name,
            "checked_count": self.shopping_list.checked_count,
            "updated_at": self.shopping_list.updated_at,
        }


def _chore(occurrence: Json) -> dict[str, Any]:
    task = occurrence.get("task") or {}
    assignee = occurrence.get("assignee") or {}
    return {
        "occurrence_id": occurrence.get("id"),
        "chore_id": occurrence.get("cleaning_task_id"),
        "name": task.get("name") or "",
        "icon": task.get("icon"),
        "area": task.get("area"),
        "due_on": occurrence.get("due_on"),
        "assignee": assignee.get("name"),
        "assignee_id": assignee.get("id"),
        # Who may be credited with it; empty: anyone in the circle.
        "pool": task.get("pool_user_ids") or [],
    }


class _ChoresSensor(HouseholdEntity, SensorEntity):
    """Open chores of one household, by due date; `complete_chore` takes any of their `occurrence_id`s."""

    key: str

    def __init__(self, coordinator: HomebearsCoordinator, household: Household) -> None:
        super().__init__(coordinator, household, self.key)
        self._attr_translation_key = self.key

    def _occurrences(self) -> list[Json]:
        raise NotImplementedError

    @property
    def native_value(self) -> int:
        return len(self._occurrences())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        chores = [_chore(occurrence) for occurrence in self._occurrences()]
        return {"chores": chores, "names": ", ".join(chore["name"] for chore in chores)}


class ChoresOpenTodaySensor(_ChoresSensor):
    key = CHORES_OPEN_TODAY

    def _occurrences(self) -> list[Json]:
        return self.household.open_today


class ChoresThisWeekSensor(_ChoresSensor):
    """Due Monday to Sunday of this week, including the days already past."""

    key = CHORES_THIS_WEEK

    def _occurrences(self) -> list[Json]:
        return self.household.this_week


class ChoresOverdueSensor(_ChoresSensor):
    """Still open from before this week, up to 30 days back."""

    key = CHORES_OVERDUE

    def _occurrences(self) -> list[Json]:
        return self.household.overdue


def dish_title(dish: Json) -> str | None:
    return (dish.get("recipe") or {}).get("title") or dish.get("text") or None


def meal_title(dishes: list[Json]) -> str | None:
    """The slot's dishes joined, cut to fit a state."""
    title = " + ".join(t for t in map(dish_title, dishes) if t)
    if len(title) <= MAX_LENGTH_STATE_STATE:
        return title or None
    return title[: MAX_LENGTH_STATE_STATE - 1].rstrip() + "…"


def slot_cooked(dishes: list[Json]) -> bool | None:
    """True or false once every dish is decided alike, else null."""
    decided = {d.get("cooked") for d in dishes}
    return decided.pop() if len(decided) == 1 else None


class MealSensor(HouseholdEntity, SensorEntity):
    """What the household plans to eat in one slot today (one or more dishes); tomorrow's in the attributes."""

    def __init__(self, coordinator: HomebearsCoordinator, household: Household, slot: str) -> None:
        super().__init__(coordinator, household, meal_key(slot))
        self.slot = slot
        self._attr_translation_key = meal_key(slot)

    @property
    def available(self) -> bool:
        return super().available and self.household.meals is not None

    @property
    def native_value(self) -> str | None:
        return meal_title(self.household.dishes(self.slot, self.household.today))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        today = self.household.dishes(self.slot, self.household.today)
        tomorrow = self.household.dishes(self.slot, self.household.today + timedelta(days=1))
        return {
            "date": self.household.today.isoformat(),
            # The first dish's, as before a slot could hold several.
            "recipe_id": next(((d.get("recipe") or {}).get("id") for d in today), None),
            "cooked": slot_cooked(today),
            "dishes": [
                {
                    "id": d.get("id"),
                    "title": dish_title(d),
                    "recipe_id": (d.get("recipe") or {}).get("id"),
                    # Null until decided, then whether it was cooked.
                    "cooked": d.get("cooked"),
                }
                for d in today
            ],
            "tomorrow": meal_title(tomorrow),
        }


def meal_key(slot: str) -> str:
    return f"meal_{slot}"


class MembersSensor(CircleEntity, SensorEntity):
    """The circle's members, for crediting a chore to someone (`credited_user_id` is a member's `id`)."""

    _attr_translation_key = MEMBERS

    def __init__(self, coordinator: HomebearsCoordinator) -> None:
        super().__init__(coordinator, MEMBERS)

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.members is not None

    @property
    def native_value(self) -> int:
        return len(self.coordinator.data.members or [])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        # Ids and names only: the members page also carries emails, which would land in the recorder.
        return {
            "members": [
                {"id": member.get("user_id"), "name": member.get("name")}
                for member in self.coordinator.data.members or []
            ]
        }


class NextBillDueSensor(CircleEntity, SensorEntity):
    """The next bill to pay: the oldest due still waiting to be booked or skipped (`pending`, bookable by its
    `due_id`), else the bill due next (`upcoming`, no due yet). The pending dues in `dues`, the bills to come in
    `upcoming`."""

    _attr_translation_key = NEXT_BILL_DUE
    _attr_device_class = SensorDeviceClass.DATE

    def __init__(self, coordinator: HomebearsCoordinator) -> None:
        super().__init__(coordinator, NEXT_BILL_DUE)

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.bill_dues is not None

    @property
    def native_value(self) -> date | None:
        bill = self._next()
        return date.fromisoformat(bill["due_on"]) if bill else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {**(self._next() or {}), "dues": self._pending(), "upcoming": self._upcoming()}

    def _next(self) -> dict[str, Any] | None:
        # A pending due is never later than today, an upcoming bill never earlier; min() decides all the same.
        candidates = [*self._pending()[:1], *self._upcoming()[:1]]
        return min(candidates, key=lambda bill: bill["due_on"]) if candidates else None

    def _pending(self) -> list[dict[str, Any]]:
        return [
            self._bill(due, "pending", due.get("id"), due.get("bill_id"), due.get("due_on"))
            for due in self.coordinator.data.bill_dues or []
        ]

    def _upcoming(self) -> list[dict[str, Any]]:
        bills = [b for b in self.coordinator.data.bills or [] if b.get("next_due_on")]
        return [
            self._bill(b, "upcoming", None, b.get("id"), b["next_due_on"])
            for b in sorted(bills, key=lambda b: b["next_due_on"])
        ]

    def _bill(
        self, row: Json, status: str, due_id: str | None, bill_id: str | None, due_on: str | None
    ) -> dict[str, Any]:
        payer_id = row.get("paid_by_user_id")
        payer = next((m.get("name") for m in self.coordinator.data.members or [] if m.get("user_id") == payer_id), None)
        amount_minor, currency = row.get("amount_minor"), row.get("currency") or ""
        return {
            "status": status,
            "due_id": due_id,
            "bill_id": bill_id,
            "name": row.get("title"),
            "due_on": due_on,
            "amount": None if amount_minor is None else float(from_minor(amount_minor, currency)),
            "amount_minor": amount_minor,
            "currency": row.get("currency"),
            "payer": payer,
            "payer_id": payer_id,
        }


class MyBalanceSensor(CircleEntity, SensorEntity):
    """The key owner's net balance in the circle's main currency: positive when the others owe them."""

    _attr_translation_key = MY_BALANCE
    _attr_device_class = SensorDeviceClass.MONETARY

    def __init__(self, coordinator: HomebearsCoordinator) -> None:
        super().__init__(coordinator, MY_BALANCE)

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.balance is not None

    @property
    def native_value(self) -> Decimal | None:
        balance = self.coordinator.data.balance
        return None if balance is None else from_minor(balance.get("net_minor") or 0, balance.get("currency") or "")

    @property
    def native_unit_of_measurement(self) -> str | None:
        return (self.coordinator.data.balance or {}).get("currency")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"balance_minor": (self.coordinator.data.balance or {}).get("net_minor")}


class UnreadNotificationsSensor(CircleEntity, SensorEntity):
    """The key owner's unread notifications of this circle; the newest in the attributes."""

    _attr_translation_key = UNREAD_NOTIFICATIONS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: HomebearsCoordinator) -> None:
        super().__init__(coordinator, UNREAD_NOTIFICATIONS)

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.notifications is not None

    @property
    def native_value(self) -> int:
        notifications = self.coordinator.data.notifications
        return 0 if notifications is None else notifications.total

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        notifications = self.coordinator.data.notifications
        newest = notifications.unread[:NOTIFICATIONS_SHOWN] if notifications else []
        return {
            "notifications": [
                {key: n.get(key) for key in ("id", "event", "title", "body", "path", "created_at")} for n in newest
            ]
        }


def _pantry_item(item: Json) -> dict[str, Any]:
    return {
        "id": item.get("id"),
        "name": item.get("name"),
        "quantity": item.get("quantity"),
        "unit": item.get("unit"),
        "status": item.get("status"),
        "location": item.get("location"),
        "best_before": item.get("best_before"),
    }


class _PantryLowStock(SensorEntity):
    """What is low or out: the state to trigger a shopping reminder on."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    coordinator: HomebearsCoordinator
    pantry_household_id: str | None = None

    @property
    def native_value(self) -> int:
        return len(self.coordinator.data.pantry_low(self.pantry_household_id))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        items = [_pantry_item(item) for item in self.coordinator.data.pantry_low(self.pantry_household_id)]
        return {"items": items, "names": ", ".join(item["name"] or "" for item in items)}


class _PantryExpiring(SensorEntity):
    """What expires within 3 days or has expired."""

    coordinator: HomebearsCoordinator
    pantry_household_id: str | None = None

    @property
    def native_value(self) -> int:
        return len(self.coordinator.data.pantry_expiring(self.pantry_household_id))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        items = [
            {**_pantry_item(item), "expiry": item.get("expiry")}
            for item in self.coordinator.data.pantry_expiring(self.pantry_household_id)
        ]
        return {"items": items, "names": ", ".join(item["name"] or "" for item in items)}


class _PantryItems(SensorEntity):
    """Everything in the pantry; the actions take any pantry sensor as their target."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    coordinator: HomebearsCoordinator
    pantry_household_id: str | None = None

    @property
    def native_value(self) -> int:
        return len(self.coordinator.data.pantry_at(self.pantry_household_id))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"items": [_pantry_item(item) for item in self.coordinator.data.pantry_at(self.pantry_household_id)]}


class PantryLowStockSensor(PantryEntity, _PantryLowStock):
    """Every pantry of the circle."""

    _attr_translation_key = PANTRY_LOW_STOCK

    def __init__(self, coordinator: HomebearsCoordinator) -> None:
        super().__init__(coordinator, PANTRY_LOW_STOCK)


class PantryExpiringSensor(PantryEntity, _PantryExpiring):
    _attr_translation_key = PANTRY_EXPIRING

    def __init__(self, coordinator: HomebearsCoordinator) -> None:
        super().__init__(coordinator, PANTRY_EXPIRING)


class PantryItemsSensor(PantryEntity, _PantryItems):
    _attr_translation_key = PANTRY_ITEMS

    def __init__(self, coordinator: HomebearsCoordinator) -> None:
        super().__init__(coordinator, PANTRY_ITEMS)


class _HouseholdPantry(HouseholdEntity):
    """A household's view of the pantry, unavailable like the circle's when the pantry cannot be read."""

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.pantry is not None


class HouseholdPantryLowStockSensor(_HouseholdPantry, _PantryLowStock):
    """One household's own and the shared stock, on its device."""

    _attr_translation_key = f"household_{PANTRY_LOW_STOCK}"

    def __init__(self, coordinator: HomebearsCoordinator, household: Household) -> None:
        super().__init__(coordinator, household, PANTRY_LOW_STOCK)
        self.pantry_household_id = household.id


class HouseholdPantryExpiringSensor(_HouseholdPantry, _PantryExpiring):
    _attr_translation_key = f"household_{PANTRY_EXPIRING}"

    def __init__(self, coordinator: HomebearsCoordinator, household: Household) -> None:
        super().__init__(coordinator, household, PANTRY_EXPIRING)
        self.pantry_household_id = household.id


class HouseholdPantryItemsSensor(_HouseholdPantry, _PantryItems):
    _attr_translation_key = f"household_{PANTRY_ITEMS}"

    def __init__(self, coordinator: HomebearsCoordinator, household: Household) -> None:
        super().__init__(coordinator, household, PANTRY_ITEMS)
        self.pantry_household_id = household.id
