"""The Homebears integration: shopping lists, chores and the pantry of a Homebears circle."""

from __future__ import annotations

from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import HomebearsClient
from .const import (
    CONF_BASE_URL,
    CONF_HOUSEHOLDS,
    CONF_PANTRY,
    CONF_SHOPPING_LISTS,
    DOMAIN,
    PANTRY_EXPIRING,
    PANTRY_ITEMS,
    PANTRY_LOW_STOCK,
)
from .coordinator import HomebearsConfigEntry, HomebearsCoordinator
from .entity import pantry_device_id
from .services import async_setup_services

PANTRY_SENSOR_SUFFIXES = tuple(f"_{key}" for key in (PANTRY_LOW_STOCK, PANTRY_EXPIRING, PANTRY_ITEMS))

PLATFORMS = [Platform.SENSOR, Platform.TODO]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HomebearsConfigEntry) -> bool:
    client = HomebearsClient(async_get_clientsession(hass), entry.data[CONF_BASE_URL], entry.data[CONF_API_KEY])
    coordinator = HomebearsCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    _remove_stale_devices(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HomebearsConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


@callback
def _remove_stale_devices(hass: HomeAssistant, entry: HomebearsConfigEntry) -> None:
    """Drop the devices of deselected lists, households and pantry, with their entities, the circle's once no
    household is selected, and the pantry sensors of households when the pantry is deselected.

    Goes by the selection, not by what the last poll returned: a list the API refuses for a moment must not lose
    the names and areas the user gave its entities.
    """
    selected = [*entry.options.get(CONF_SHOPPING_LISTS, []), *entry.options.get(CONF_HOUSEHOLDS, [])]
    if entry.options.get(CONF_HOUSEHOLDS):
        selected.append(entry.runtime_data.circle_id)
    if entry.options.get(CONF_PANTRY):
        selected.append(pantry_device_id(entry.runtime_data.circle_id))
    current = {(DOMAIN, homebears_id) for homebears_id in selected}
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if not device.identifiers & current:
            registry.async_remove_device(device.id)
    if not entry.options.get(CONF_PANTRY):
        # Households keep their device, so their pantry sensors have to go one by one.
        entities = er.async_get(hass)
        for entity in er.async_entries_for_config_entry(entities, entry.entry_id):
            if entity.unique_id.endswith(PANTRY_SENSOR_SUFFIXES):
                entities.async_remove(entity.entity_id)
