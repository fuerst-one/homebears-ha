"""Polls the selected shopping lists and households of one circle, its members, pantry, notifications, calendar
and money, and raises a Repair while the key lacks a scope one of them needs."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import HomebearsApiError, HomebearsAuthError, HomebearsClient, HomebearsError, HomebearsScopeError, Json
from .const import (
    APP_URL,
    CONF_BASE_URL,
    CONF_CALENDAR,
    CONF_CIRCLE_ID,
    CONF_HOUSEHOLDS,
    CONF_PANTRY,
    CONF_SHOPPING_LISTS,
    DEFAULT_BASE_URL,
    DEFAULT_CALENDAR,
    DOMAIN,
    EVENT_NOTIFICATION,
    EVENT_PANTRY_LOW_STOCK,
    ISSUE_MISSING_SCOPES,
    SLOW_UPDATE_INTERVAL,
    UPDATE_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

# Short, so a run of quick to-do edits shows up at once instead of after the default 10 s cooldown.
REFRESH_COOLDOWN = 1.0

# How far back overdue chores reach, as in the app's own overdue list.
OVERDUE_LOOKBACK = timedelta(days=30)

# For this long after a Repair appears the slow part is read on every poll, so it clears within a minute of the
# key's upgrade; a key that stays without the scope falls back to the slow interval.
REPAIR_WINDOW = timedelta(minutes=10)

# Notifications already announced, newest kept; more than one poll ever reads, so an id that drops out of the rows
# read and comes back is not announced twice.
SEEN_NOTIFICATIONS = 1000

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
    # Chores without a schedule, done whenever needed.
    on_demand_chores: list[Json] = field(default_factory=list)
    # Today's and tomorrow's planned slots; None: the key may not read the meal plan.
    meals: list[Json] | None = None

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

    @property
    def due_by_today(self) -> list[Json]:
        """Open today or left open from an earlier day."""
        today = self.today.isoformat()
        return [o for o in self.open_chores if (o.get("due_on") or "") <= today]

    def lone_dish_slot(self, dish_id: str) -> tuple[date, str] | None:
        """The day and slot of a known dish that is the only one planned there."""
        dish = next((m for m in self.meals or [] if m.get("id") == dish_id), None)
        if dish is None:
            return None
        day = date.fromisoformat(dish["date"])
        return (day, dish["slot"]) if len(self.dishes(dish["slot"], day)) == 1 else None

    def dishes(self, slot: str, day: date) -> list[Json]:
        """The slot's planned dishes in the household's order (the API lists them by position)."""
        return [m for m in self.meals or [] if m.get("slot") == slot and m.get("date") == day.isoformat()]


@dataclass(frozen=True, slots=True)
class Notifications:
    unread: list[Json]
    # The API's count, which may exceed what was read.
    total: int


@dataclass(slots=True)
class Reads:
    """What one fetch could not read: the scopes the key lacks, and whether the API refused anything else."""

    missing: set[str] = field(default_factory=set)
    refused: bool = False


@dataclass(frozen=True, slots=True)
class SlowData:
    """What is read every few minutes only; None where the key may not read it."""

    # The app's home screen; it leaves out a section (agenda, balances) the key may not read.
    dashboard: Json | None
    bill_dues: list[Json] | None
    bills: list[Json] | None
    missing_scopes: frozenset[str]


@dataclass(frozen=True, slots=True)
class HomebearsData:
    shopping_lists: dict[str, ShoppingList]
    households: dict[str, Household]
    # None: the pantry is not selected, or the key may not read it.
    pantry: list[Json] | None = None
    # None: neither chores nor bills need them, or the key may not read them.
    members: list[Json] | None = None
    notifications: Notifications | None = None
    # The calendar's next seven days from the circle's today; None: switched off, or the key may not read it.
    agenda: list[Json] | None = None
    # The key owner's net balance in the circle's main currency: `{circle_id, currency, net_minor}`.
    balance: Json | None = None
    # Pending dues, oldest first, and the recurring bills; None: the key may not read money.
    bill_dues: list[Json] | None = None
    bills: list[Json] | None = None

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
        # Ids as keys of a dict, oldest first: an ordered set.
        self._seen_notifications: dict[str, None] | None = None
        self._notification_floor: datetime | None = None
        self._slow: SlowData | None = None
        self._slow_read_at: datetime | None = None
        # Bumped by every money write, so a slow read begun before it is not kept as current.
        self._slow_generation = 0
        self._reported_scopes: frozenset[str] | None = None
        self._repair_since: datetime | None = None

    @callback
    def async_invalidate_money(self) -> None:
        """Balances or dues changed: read them on the next poll, and do not keep a read already under way."""
        self._slow_generation += 1
        self._slow_read_at = None

    async def async_request_money_refresh(self) -> None:
        """After a write that changes balances or dues: read them now rather than within minutes."""
        self.async_invalidate_money()
        await self.async_request_refresh()

    async def _async_update_data(self) -> HomebearsData:
        options = self.config_entry.options
        calendar = options.get(CONF_CALENDAR, DEFAULT_CALENDAR)
        reads = Reads()
        try:
            shopping_lists, households, pantry, notifications, slow = await asyncio.gather(
                self._fetch_shopping_lists(options.get(CONF_SHOPPING_LISTS, []), reads),
                self._fetch_households(options.get(CONF_HOUSEHOLDS, []), reads),
                self._fetch_pantry(options.get(CONF_PANTRY, False), reads),
                self._fetch_notifications(reads),
                self._fetch_slow(calendar),
            )
            # For crediting chores and naming who pays a bill.
            members = (
                await self._readable(self.client.get_members(self.circle_id), reads, "households:read")
                if households or slow.bill_dues is not None or slow.bills is not None
                else None
            )
        except HomebearsAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except HomebearsError as err:
            raise UpdateFailed(str(err)) from err
        dashboard = slow.dashboard or {}
        data = HomebearsData(
            shopping_lists,
            households,
            pantry,
            members,
            notifications,
            agenda=dashboard.get("agenda") if calendar else None,
            balance=next((b for b in dashboard.get("balances") or [] if b.get("circle_id") == self.circle_id), None),
            bill_dues=slow.bill_dues,
            bills=slow.bills,
        )
        self._announce_low_stock(data)
        self._announce_notifications(data)
        self._report_missing_scopes(reads.missing | slow.missing_scopes)
        return data

    async def _fetch_slow(self, calendar: bool) -> SlowData:
        now = dt_util.utcnow()
        previous = self._slow
        if previous is not None and not self._slow_due(previous, now):
            return previous
        generation = self._slow_generation
        reads = Reads()
        dashboard, bill_dues, bills = await asyncio.gather(
            self._readable(self.client.get_dashboard(self.circle_id), reads, keep=previous and previous.dashboard),
            self._readable(
                self.client.get_bill_dues(self.circle_id), reads, "money:read", keep=previous and previous.bill_dues
            ),
            self._readable(
                self.client.get_bills(self.circle_id), reads, "money:read", keep=previous and previous.bills
            ),
        )
        # The dashboard leaves out a section the key may not read instead of refusing it.
        if dashboard is not None:
            if calendar and "agenda" not in dashboard:
                reads.missing.add("calendar:read")
            if "balances" not in dashboard:
                reads.missing.add("money:read")
        if reads.refused and previous is not None:
            # What was kept from the last read still lacks what it lacked then.
            reads.missing |= previous.missing_scopes
        slow = SlowData(dashboard, bill_dues, bills, frozenset(reads.missing))
        # A read begun before a money write may predate it: shown this once, but read again on the next poll.
        if generation == self._slow_generation:
            self._slow = slow
            # Refused for a moment (rate limit, gone meanwhile): tried again on the next poll.
            self._slow_read_at = None if reads.refused else now
        return slow

    def _slow_due(self, slow: SlowData, now: datetime) -> bool:
        if self._slow_read_at is None:
            return True
        if slow.missing_scopes and self._repair_since is not None and now - self._repair_since < REPAIR_WINDOW:
            return True
        return now - self._slow_read_at >= SLOW_UPDATE_INTERVAL

    async def _fetch_notifications(self, reads: Reads) -> Notifications | None:
        # Per circle, so two entries of one account never announce the same notification twice.
        answer = await self._readable(self.client.get_unread_notifications(self.circle_id), reads, "notifications:read")
        return None if answer is None else Notifications(*answer)

    async def _fetch_pantry(self, selected: bool, reads: Reads) -> list[Json] | None:
        if not selected:
            return None
        items = await self._readable(self.client.get_pantry(self.circle_id), reads, "pantry:read")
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

    def _announce_notifications(self, data: HomebearsData) -> None:
        """Fires an event per notification that became unread since the last poll, oldest first; the first poll only
        learns. Older unread ones that come into view once newer ones are read are not new."""
        if data.notifications is None:
            return
        unread = data.notifications.unread  # newest first
        seen, floor = self._seen_notifications, self._notification_floor
        if seen is not None:
            new = [n for n in unread if n["id"] not in seen and not _created_by(n, floor)]
            for notification in reversed(new):
                self.hass.bus.async_fire(
                    EVENT_NOTIFICATION,
                    {
                        "circle_id": self.circle_id,
                        "notification_id": notification["id"],
                        "event": notification.get("event"),
                        "title": notification.get("title"),
                        "body": notification.get("body"),
                        "path": notification.get("path"),
                        "created_at": notification.get("created_at"),
                    },
                )
        seen = seen or {}
        for notification in reversed(unread):
            seen.pop(notification["id"], None)
            seen[notification["id"]] = None
        while len(seen) > SEEN_NOTIFICATIONS:
            del seen[next(iter(seen))]
        self._seen_notifications = seen
        # With more unread than were read, the oldest one read marks where the unseen older ones begin.
        truncated = bool(unread) and data.notifications.total > len(unread)
        self._notification_floor = _created_at(unread[-1]) if truncated else None

    def _report_missing_scopes(self, missing: set[str] | frozenset[str]) -> None:
        """One Repair per entry naming every scope the last full read lacked; gone once nothing is missing."""
        missing = frozenset(missing)
        if missing == self._reported_scopes:
            return
        if not self._reported_scopes:
            self._repair_since = dt_util.utcnow()
        self._reported_scopes = missing
        issue_id = missing_scopes_issue_id(self.config_entry.entry_id)
        if not missing:
            self._repair_since = None
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        hosted = self.config_entry.data[CONF_BASE_URL] == DEFAULT_BASE_URL
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_MISSING_SCOPES,
            translation_placeholders={"circle": self.config_entry.title, "scopes": ", ".join(sorted(missing))},
            learn_more_url=f"{APP_URL}/settings/integrations" if hosted else None,
        )

    async def _fetch_shopping_lists(self, selected: list[str], reads: Reads) -> dict[str, ShoppingList]:
        rows = await self._selected_rows(
            self.client.get_shopping_lists, selected, reads, "shopping lists", "shopping:read"
        )
        items = await asyncio.gather(
            *(self._readable(self.client.get_items(self.circle_id, r["id"]), reads, "shopping:read") for r in rows)
        )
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

    async def _fetch_households(self, selected: list[str], reads: Reads) -> dict[str, Household]:
        rows = await self._selected_rows(self.client.get_households, selected, reads, "households", "households:read")
        households = [
            Household(row["id"], row.get("name") or "", await self._timezone(row.get("timezone")), []) for row in rows
        ]
        read = await asyncio.gather(*(self._fetch_household(h, reads) for h in households))
        return {h.id: h for h in read if h is not None}

    async def _fetch_household(self, household: Household, reads: Reads) -> Household | None:
        """None when its chores cannot be read: a household gone from the API, or a key without cleaning:read."""
        h, client = household, self.client
        open_chores, chores, meals = await asyncio.gather(
            self._readable(
                client.get_open_occurrences(
                    self.circle_id, h.id, h.today - OVERDUE_LOOKBACK, h.week_start + timedelta(days=6)
                ),
                reads,
                "cleaning:read",
            ),
            self._readable(client.get_chores(self.circle_id, h.id), reads, "cleaning:read"),
            self._readable(
                client.get_meal_plan(self.circle_id, h.id, h.today, h.today + timedelta(days=1)), reads, "meals:read"
            ),
        )
        if open_chores is None:
            return None
        return Household(
            h.id,
            h.name,
            h.timezone,
            sorted(open_chores, key=lambda o: o.get("due_on") or ""),
            [c for c in chores or [] if c.get("on_demand") and not c.get("paused")],
            meals,
        )

    async def _selected_rows(
        self, fetch: Callable[[str], Awaitable[list[Json]]], selected: list[str], reads: Reads, what: str, scope: str
    ) -> list[Json]:
        if not selected:
            return []
        rows = await self._readable(fetch(self.circle_id), reads, scope)
        if rows is None:
            _LOGGER.warning("The API key may no longer read the %s of circle %s", what, self.circle_id)
            return []
        return [row for row in rows if row.get("id") in selected]

    @staticmethod
    async def _readable[T](
        request: Awaitable[T], reads: Reads, scope: str | None = None, keep: T | None = None
    ) -> T | None:
        """The answer, or None when the key lacks the scope (noted in `reads` for the Repair); `keep` when the API
        refuses this one resource otherwise (deleted meanwhile, rate limited)."""
        try:
            return await request
        except HomebearsAuthError:
            raise
        except HomebearsScopeError as err:
            _LOGGER.debug("Skipping a resource the key lacks a scope for: %s", err)
            if needed := err.required_scope or scope:
                reads.missing.add(needed)
            return None
        except HomebearsApiError as err:
            _LOGGER.debug("Skipping a resource Homebears refused: %s", err)
            reads.refused = True
            return keep

    @staticmethod
    async def _timezone(name: str | None) -> tzinfo:
        # The household's own day decides what "today" is; Home Assistant's zone only when it has none we know.
        try:
            zone = await dt_util.async_get_time_zone(name) if name else None
        except ValueError:  # a malformed key such as an absolute path, not just an unknown zone
            zone = None
        return zone or dt_util.get_default_time_zone()


def missing_scopes_issue_id(entry_id: str) -> str:
    return f"{ISSUE_MISSING_SCOPES}_{entry_id}"


def _created_at(notification: Json) -> datetime | None:
    return dt_util.parse_datetime(notification.get("created_at") or "")


def _created_by(notification: Json, floor: datetime | None) -> bool:
    created = _created_at(notification)
    return floor is not None and created is not None and created <= floor
