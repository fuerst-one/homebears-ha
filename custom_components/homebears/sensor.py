"""Open-items sensor per shopping list, chores-open-today sensor per household, and pantry stock sensors for the
circle and each household (its own and the shared items)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Json
from .const import CHORES_OPEN_TODAY, OPEN_ITEMS, PANTRY_EXPIRING, PANTRY_ITEMS, PANTRY_LOW_STOCK
from .coordinator import HomebearsConfigEntry, HomebearsCoordinator, Household, ShoppingList
from .entity import HouseholdEntity, PantryEntity, ShoppingListEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: HomebearsConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    data = entry.runtime_data.data
    async_add_entities(
        [
            *(OpenItemsSensor(entry.runtime_data, shopping_list) for shopping_list in data.shopping_lists.values()),
            *(ChoresOpenTodaySensor(entry.runtime_data, household) for household in data.households.values()),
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


class ChoresOpenTodaySensor(HouseholdEntity, SensorEntity):
    _attr_translation_key = CHORES_OPEN_TODAY

    def __init__(self, coordinator: HomebearsCoordinator, household: Household) -> None:
        super().__init__(coordinator, household, CHORES_OPEN_TODAY)

    @property
    def native_value(self) -> int:
        return len(self.household.open_today)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        chores = [
            {
                "occurrence_id": occurrence.get("id"),
                "chore_id": occurrence.get("cleaning_task_id"),
                "name": (occurrence.get("task") or {}).get("name") or "",
                "assignee": (occurrence.get("assignee") or {}).get("name"),
            }
            for occurrence in self.household.open_today
        ]
        return {"chores": chores, "names": ", ".join(chore["name"] for chore in chores)}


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
