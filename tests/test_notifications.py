"""Tests for the unread-notifications sensor, its event and mark_notifications_read."""

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.homebears.const import DOMAIN, EVENT_NOTIFICATION

from .conftest import (
    BASE_URL,
    CIRCLE_ID,
    NOTIFICATIONS,
    notification,
    page,
    register_api,
    register_new_areas,
    requested,
    setup_integration,
    writes,
)

UNREAD = "sensor.flat_unread_notifications"


async def test_unread_notifications_of_the_circle(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)

    state = hass.states.get(UNREAD)
    assert state.state == "2"
    # Newest first, as the API lists them.
    assert [n["title"] for n in state.attributes["notifications"]] == ["Ben paid rent", "Anna added milk"]
    assert state.attributes["notifications"][0] == {
        "id": "n2",
        "event": "shopping.items_added",
        "title": "Ben paid rent",
        "body": "Ben paid rent body",
        "path": f"/c/{CIRCLE_ID}/shopping",
        "created_at": "2026-11-24T07:30:00Z",
    }
    [url] = requested(aioclient_mock, "/notifications")
    assert (url.query["unread"], url.query["circle_id"]) == ("1", CIRCLE_ID)


async def test_a_new_notification_fires_an_event_once(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    events = async_capture_events(hass, EVENT_NOTIFICATION)
    await setup_integration(hass, config_entry)
    # The first poll only learns what is unread already.
    assert events == []

    for _ in range(2):
        aioclient_mock.clear_requests()
        register_new_areas(
            aioclient_mock, notifications=[notification("n3", "Rent is due", "2026-11-24T07:45:00Z"), *NOTIFICATIONS]
        )
        register_api(aioclient_mock)
        await config_entry.runtime_data.async_refresh()
        await hass.async_block_till_done()

    assert len(events) == 1
    assert events[0].data == {
        "circle_id": CIRCLE_ID,
        "notification_id": "n3",
        "event": "shopping.items_added",
        "title": "Rent is due",
        "body": "Rent is due body",
        "path": f"/c/{CIRCLE_ID}/shopping",
        "created_at": "2026-11-24T07:45:00Z",
    }
    assert hass.states.get(UNREAD).state == "3"


async def poll_notifications(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, entry, answer) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}/notifications", json=answer)
    register_api(aioclient_mock)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def test_a_notification_back_in_the_read_window_does_not_fire_again(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    events = async_capture_events(hass, EVENT_NOTIFICATION)
    await setup_integration(hass, config_entry)
    newest = notification("n3", "Rent is due", "2026-11-24T07:45:00Z")

    # n1 drops below the rows read, then comes back once n3 is read.
    await poll_notifications(
        hass,
        aioclient_mock,
        config_entry,
        {**page([newest, NOTIFICATIONS[0]]), "meta": {"page": 1, "per_page": 100, "total": 3, "last_page": 1}},
    )
    await poll_notifications(hass, aioclient_mock, config_entry, page(NOTIFICATIONS))

    assert [e.data["notification_id"] for e in events] == ["n3"]


async def test_older_unread_notifications_coming_into_view_do_not_fire(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    events = async_capture_events(hass, EVENT_NOTIFICATION)
    # More unread than are read: only the newest are seen at first.
    aioclient_mock.get(
        f"{BASE_URL}/notifications",
        json={"data": [NOTIFICATIONS[0]], "meta": {"page": 1, "per_page": 100, "total": 2, "last_page": 1}},
    )
    register_api(aioclient_mock)
    await setup_integration(hass, config_entry)

    await poll_notifications(hass, aioclient_mock, config_entry, page([NOTIFICATIONS[1]]))

    assert events == []


async def test_mark_notifications_read(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    aioclient_mock.post(f"{BASE_URL}/notifications/read-all", json={"data": {"updated": 2}})
    aioclient_mock.post(f"{BASE_URL}/notifications/n1/read", json={"data": NOTIFICATIONS[0]})
    await setup_integration(hass, config_entry)

    await hass.services.async_call(DOMAIN, "mark_notifications_read", {}, blocking=True)
    await hass.services.async_call(
        DOMAIN, "mark_notifications_read", {"entity_id": UNREAD, "notification_id": "n1"}, blocking=True
    )

    assert writes(aioclient_mock) == [
        ("POST", f"{BASE_URL}/notifications/read-all", {"circle_id": CIRCLE_ID}),
        ("POST", f"{BASE_URL}/notifications/n1/read", None),
    ]
