"""Base entities: one device per shopping list, per household, for the circle and for its pantry."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_BASE_URL, DEFAULT_BASE_URL, DOMAIN
from .coordinator import HomebearsCoordinator, Household, ShoppingList

APP_URL = "https://my.homebears.app"


class HomebearsEntity(CoordinatorEntity[HomebearsCoordinator]):
    _attr_has_entity_name = True

    def _app_link(self, path: str) -> str | None:
        # Only the hosted service has a known web app; a self-hosted API base gets no link.
        if self.coordinator.config_entry.data[CONF_BASE_URL] != DEFAULT_BASE_URL:
            return None
        return f"{APP_URL}/c/{self.coordinator.circle_id}{path}"


class ShoppingListEntity(HomebearsEntity):
    def __init__(self, coordinator: HomebearsCoordinator, shopping_list: ShoppingList, key: str | None) -> None:
        super().__init__(coordinator)
        self.list_id = shopping_list.id
        self._attr_unique_id = shopping_list.id if key is None else f"{shopping_list.id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, shopping_list.id)},
            name=shopping_list.name,
            manufacturer="Homebears",
            model="Shopping list",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=self._app_link(f"/shopping/{shopping_list.id}"),
        )

    @property
    def shopping_list(self) -> ShoppingList:
        return self.coordinator.data.shopping_lists[self.list_id]

    @property
    def available(self) -> bool:
        return super().available and self.list_id in self.coordinator.data.shopping_lists


class HouseholdEntity(HomebearsEntity):
    def __init__(self, coordinator: HomebearsCoordinator, household: Household, key: str) -> None:
        super().__init__(coordinator)
        self.household_id = household.id
        self._attr_unique_id = f"{household.id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, household.id)},
            name=household.name,
            manufacturer="Homebears",
            model="Household",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=self._app_link("/cleaning"),
        )

    @property
    def household(self) -> Household:
        return self.coordinator.data.households[self.household_id]

    @property
    def available(self) -> bool:
        return super().available and self.household_id in self.coordinator.data.households


class CircleEntity(HomebearsEntity):
    """The circle itself, one device per config entry while a household is selected."""

    def __init__(self, coordinator: HomebearsCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.circle_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.circle_id)},
            name=coordinator.config_entry.title,
            manufacturer="Homebears",
            model="Circle",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=self._app_link(""),
        )


class PantryEntity(HomebearsEntity):
    """The circle's pantry, one device per config entry; unique ids start with `{circle_id}_pantry_`."""

    def __init__(self, coordinator: HomebearsCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{pantry_device_id(coordinator.circle_id)}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, pantry_device_id(coordinator.circle_id))},
            name=f"{coordinator.config_entry.title} pantry",
            manufacturer="Homebears",
            model="Pantry",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=self._app_link("/shopping/pantry"),
        )

    @property
    def pantry(self) -> list:
        return self.coordinator.data.pantry or []

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.pantry is not None


def pantry_device_id(circle_id: str) -> str:
    return f"{circle_id}_pantry"
