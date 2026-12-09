"""The Homebears integration: shopping lists, chores, pantry, meals, calendar, money and notifications of a
Homebears circle."""

from __future__ import annotations

from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import HomebearsClient
from .const import (
    CALENDAR,
    CONF_BASE_URL,
    CONF_CALENDAR,
    CONF_HOUSEHOLDS,
    CONF_PANTRY,
    CONF_SHOPPING_LISTS,
    DEFAULT_CALENDAR,
    DOMAIN,
    MEMBERS,
    PANTRY_EXPIRING,
    PANTRY_ITEMS,
    PANTRY_LOW_STOCK,
)
from .coordinator import HomebearsConfigEntry, HomebearsCoordinator, missing_scopes_issue_id
from .entity import pantry_device_id
from .services import async_setup_services

PANTRY_SENSOR_SUFFIXES = tuple(f"_{key}" for key in (PANTRY_LOW_STOCK, PANTRY_EXPIRING, PANTRY_ITEMS))

PLATFORMS = [Platform.CALENDAR, Platform.SENSOR, Platform.TODO]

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


async def async_remove_entry(hass: HomeAssistant, entry: HomebearsConfigEntry) -> None:
    # Kept across an unload (a reload, a restart): the key still lacks the scope until a poll finds otherwise.
    ir.async_delete_issue(hass, DOMAIN, missing_scopes_issue_id(entry.entry_id))


@callback
def _remove_stale_devices(hass: HomeAssistant, entry: HomebearsConfigEntry) -> None:
    """Drop the devices of deselected lists and households and of the deselected pantry, with their entities; the
    pantry sensors of households when the pantry is deselected, the calendar when it is switched off and the members
    sensor once no household is selected.

    Goes by the selection, not by what the last poll returned: a list the API refuses for a moment must not lose
    the names and areas the user gave its entities.
    """
    circle_id = entry.runtime_data.circle_id
    # The circle's device stays: its money and notification sensors need no selection.
    selected = [*entry.options.get(CONF_SHOPPING_LISTS, []), *entry.options.get(CONF_HOUSEHOLDS, []), circle_id]
    if entry.options.get(CONF_PANTRY):
        selected.append(pantry_device_id(circle_id))
    current = {(DOMAIN, homebears_id) for homebears_id in selected}
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if not device.identifiers & current:
            registry.async_remove_device(device.id)

    # Households and the circle keep their device, so these entities have to go one by one.
    deselected: set[str] = set()
    if not entry.options.get(CONF_HOUSEHOLDS):
        deselected.add(f"{circle_id}_{MEMBERS}")
    if not entry.options.get(CONF_CALENDAR, DEFAULT_CALENDAR):
        deselected.add(f"{circle_id}_{CALENDAR}")
    entities = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(entities, entry.entry_id):
        pantry_sensor = not entry.options.get(CONF_PANTRY) and entity.unique_id.endswith(PANTRY_SENSOR_SUFFIXES)
        if pantry_sensor or entity.unique_id in deselected:
            entities.async_remove(entity.entity_id)
