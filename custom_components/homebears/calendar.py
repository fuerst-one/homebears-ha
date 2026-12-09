"""The circle's calendar: feed events, and chores, bills and meals when the key may read them, read only."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import Json
from .const import CALENDAR, CONF_CALENDAR, DEFAULT_CALENDAR
from .coordinator import HomebearsConfigEntry, HomebearsCoordinator
from .entity import CircleEntity
from .errors import raise_for_homebears

PARALLEL_UPDATES = 0

# The longest range the API answers in one request.
MAX_RANGE = timedelta(days=62)


async def async_setup_entry(
    hass: HomeAssistant, entry: HomebearsConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    if entry.options.get(CONF_CALENDAR, DEFAULT_CALENDAR):
        async_add_entities([HomebearsCalendar(entry.runtime_data)])


class HomebearsCalendar(CircleEntity, CalendarEntity):
    _attr_name = None
    _attr_translation_key = CALENDAR

    def __init__(self, coordinator: HomebearsCoordinator) -> None:
        super().__init__(coordinator, CALENDAR)

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.agenda is not None

    @property
    def event(self) -> CalendarEvent | None:
        """The current or next event of the coming week."""
        now = dt_util.now()
        upcoming = [e for e in map(_to_event, self.coordinator.data.agenda or []) if e.end_datetime_local > now]
        return min(upcoming, key=lambda e: e.start_datetime_local, default=None)

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        client, circle_id = self.coordinator.client, self.coordinator.circle_id
        first, last = dt_util.as_local(start_date).date(), dt_util.as_local(end_date).date()
        items: dict[tuple[str, str], Json] = {}
        async with raise_for_homebears():
            while first <= last:
                chunk_last = min(last, first + MAX_RANGE - timedelta(days=1))
                for item in await client.get_calendar(circle_id, first, chunk_last):
                    # A multi-day item reaches into both ranges.
                    items[(item["id"], item.get("start_date") or "")] = item
                first = chunk_last + timedelta(days=1)
        events = [_to_event(item) for item in items.values()]
        return [e for e in events if e.end_datetime_local > start_date and e.start_datetime_local < end_date]


def _to_event(item: Json) -> CalendarEvent:
    start: date | datetime
    end: date | datetime
    if item.get("all_day") or not item.get("starts_at"):
        start = date.fromisoformat(item["start_date"])
        # The API's end day is the last day; Home Assistant's is the day after.
        end = date.fromisoformat(item.get("end_date") or item["start_date"]) + timedelta(days=1)
    else:
        # Timed items carry their offset, so they need no time zone of their own.
        start = dt_util.parse_datetime(item["starts_at"], raise_on_error=True)
        end = dt_util.parse_datetime(item["ends_at"], raise_on_error=True) if item.get("ends_at") else start
    return CalendarEvent(start=start, end=end, summary=item.get("title") or "", uid=item.get("id"))
