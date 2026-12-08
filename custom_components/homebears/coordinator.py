"""Polls the selected shopping lists and households of one circle, its members and its pantry."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, timedelta, tzinfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import HomebearsApiError, HomebearsAuthError, HomebearsClient, HomebearsError, Json
from .const import (
    CONF_CIRCLE_ID,
    CONF_HOUSEHOLDS,
    CONF_PANTRY,
    CONF_SHOPPING_LISTS,
    DOMAIN,
    EVENT_PANTRY_LOW_STOCK,
    UPDATE_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

# Short, so a run of quick to-do edits shows up at once instead of after the default 10 s cooldown.
REFRESH_COOLDOWN = 1.0

# How far back overdue chores reach, as in the app's own overdue list.
OVERDUE_LOOKBACK = timedelta(days=30)

type HomebearsConfigEntry = ConfigEntry[HomebearsCoordinator]


@dataclass(frozen=True, slots=True)
class ShoppingList:
    id: str
    name: str
    open_count: int
    checked_count: int
    updated_at: str | None
    items: list[Json]


@dataclass(frozen=True, slots=True)
class Household:
    id: str
    name: str
    timezone: tzinfo
    # Open chores from the overdue window through this Sunday, by due date.
    open_chores: list[Json]

    @property
    def today(self) -> date:
        return dt_util.now(self.timezone).date()

    @property
    def week_start(self) -> date:
        """This week's Monday, in the household's timezone, as the app counts weeks."""
        return self.today - timedelta(days=self.today.weekday())

    @property
    def open_today(self) -> list[Json]:
        today = self.today.isoformat()
        return [o for o in self.open_chores if o.get("due_on") == today]

    @property
    def this_week(self) -> list[Json]:
        monday = self.week_start.isoformat()
        return [o for o in self.open_chores if (o.get("due_on") or "") >= monday]

    @property
    def overdue(self) -> list[Json]:
        """Still open from before this week, the same cut as the app's overdue list."""
        monday = self.week_start.isoformat()
        return [o for o in self.open_chores if (o.get("due_on") or "") < monday]


@dataclass(frozen=True, slots=True)
class HomebearsData:
    shopping_lists: dict[str, ShoppingList]
    households: dict[str, Household]
    # None: the pantry is not selected, or the key may not read it.
    pantry: list[Json] | None = None
    # None: no household is selected, or the key may not read the members.
    members: list[Json] | None = None

    def pantry_at(self, household_id: str | None = None) -> list[Json]:
        """Every pantry's items, or what one household has at home: its own and the circle's shared ones."""
        return [
            item
            for item in self.pantry or []
            if household_id is None or item.get("household_id") in (None, household_id)
        ]

    def pantry_low(self, household_id: str | None = None) -> list[Json]:
        return [item for item in self.pantry_at(household_id) if item.get("is_low")]

    def pantry_expiring(self, household_id: str | None = None) -> list[Json]:
        return [item for item in self.pantry_at(household_id) if item.get("expiry")]


class HomebearsCoordinator(DataUpdateCoordinator[HomebearsData]):
    """Fetches everything the entities of one config entry show.

    A list or household gone from the API, or one the key may no longer read, drops out on its own; only an
    invalid key or an unreachable API fails the whole update.
    """

    config_entry: HomebearsConfigEntry

    def __init__(self, hass: HomeAssistant, entry: HomebearsConfigEntry, client: HomebearsClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
            request_refresh_debouncer=Debouncer(hass, _LOGGER, cooldown=REFRESH_COOLDOWN, immediate=True),
        )
        self.client = client
        self.circle_id: str = entry.data[CONF_CIRCLE_ID]
        self._low_ids: set[str] | None = None

    async def _async_update_data(self) -> HomebearsData:
        options = self.config_entry.options
        try:
            shopping_lists, households, pantry = await asyncio.gather(
                self._fetch_shopping_lists(options.get(CONF_SHOPPING_LISTS, [])),
                self._fetch_households(options.get(CONF_HOUSEHOLDS, [])),
                self._fetch_pantry(options.get(CONF_PANTRY, False)),
            )
            # Only for crediting chores, so only once a household's chores are shown.
            members = await self._readable(self.client.get_members(self.circle_id)) if households else None
        except HomebearsAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except HomebearsError as err:
            raise UpdateFailed(str(err)) from err
        data = HomebearsData(shopping_lists, households, pantry, members)
        self._announce_low_stock(data)
        return data

    async def _fetch_pantry(self, selected: bool) -> list[Json] | None:
        if not selected:
            return None
        items = await self._readable(self.client.get_pantry(self.circle_id))
        if items is None:
            _LOGGER.warning(
                "The API key may no longer read the pantry of circle %s (needs pantry:read)", self.circle_id
            )
        return items

    def _announce_low_stock(self, data: HomebearsData) -> None:
        """Fires an event per item that became low since the last poll; the first poll only learns the state."""
        if data.pantry is None:
            return
        low = {item["id"]: item for item in data.pantry_low()}
        if self._low_ids is not None:
            for item_id in low.keys() - self._low_ids:
                item = low[item_id]
                self.hass.bus.async_fire(
                    EVENT_PANTRY_LOW_STOCK,
                    {
                        "circle_id": self.circle_id,
                        "item_id": item_id,
                        "name": item.get("name"),
                        "status": item.get("status"),
                        "quantity": item.get("quantity"),
                        "unit": item.get("unit"),
                        "household_id": item.get("household_id"),
                    },
                )
        self._low_ids = set(low)

    async def _fetch_shopping_lists(self, selected: list[str]) -> dict[str, ShoppingList]:
        rows = await self._selected_rows(self.client.get_shopping_lists, selected, "shopping lists")
        items = await asyncio.gather(*(self._readable(self.client.get_items(self.circle_id, r["id"])) for r in rows))
        return {
            row["id"]: ShoppingList(
                id=row["id"],
                name=row.get("name") or "",
                open_count=row.get("open_count") or 0,
                checked_count=row.get("checked_count") or 0,
                updated_at=row.get("updated_at"),
                items=row_items,
            )
            for row, row_items in zip(rows, items, strict=True)
            if row_items is not None
        }

    async def _fetch_households(self, selected: list[str]) -> dict[str, Household]:
        rows = await self._selected_rows(self.client.get_households, selected, "households")
        households = [
            Household(row["id"], row.get("name") or "", await self._timezone(row.get("timezone")), []) for row in rows
        ]
        occurrences = await asyncio.gather(
            *(
                self._readable(
                    self.client.get_open_occurrences(
                        self.circle_id, h.id, h.today - OVERDUE_LOOKBACK, h.week_start + timedelta(days=6)
                    )
                )
                for h in households
            )
        )
        return {
            h.id: Household(h.id, h.name, h.timezone, sorted(open_chores, key=lambda o: o.get("due_on") or ""))
            for h, open_chores in zip(households, occurrences, strict=True)
            if open_chores is not None
        }

    async def _selected_rows(
        self, fetch: Callable[[str], Awaitable[list[Json]]], selected: list[str], what: str
    ) -> list[Json]:
        if not selected:
            return []
        rows = await self._readable(fetch(self.circle_id))
        if rows is None:
            _LOGGER.warning("The API key may no longer read the %s of circle %s", what, self.circle_id)
            return []
        return [row for row in rows if row.get("id") in selected]

    @staticmethod
    async def _readable(request: Awaitable[list[Json]]) -> list[Json] | None:
        """The rows, or None when the API refuses this one resource (missing scope, deleted meanwhile)."""
        try:
            return await request
        except HomebearsAuthError:
            raise
        except HomebearsApiError as err:
            _LOGGER.debug("Skipping a resource Homebears refused: %s", err)
            return None

    @staticmethod
    async def _timezone(name: str | None) -> tzinfo:
        # The household's own day decides what "today" is; Home Assistant's zone only when it has none we know.
        try:
            zone = await dt_util.async_get_time_zone(name) if name else None
        except ValueError:  # a malformed key such as an absolute path, not just an unknown zone
            zone = None
        return zone or dt_util.get_default_time_zone()
