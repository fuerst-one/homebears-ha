"""Tests for the money sensors and actions, and how often they are read."""

import uuid
from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker, AiohttpClientMockResponse

from custom_components.homebears.const import DOMAIN

from .conftest import (
    BASE_URL,
    BILL_DUES,
    CIRCLE_URL,
    bill,
    bill_due,
    dashboard,
    page,
    register_api,
    requested,
    scope_error,
    setup_integration,
    writes,
)

NEXT_BILL = "sensor.flat_next_bill_due"
BALANCE = "sensor.flat_my_balance"


def idempotency_key(action: str, request_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"homebears-ha:{action}:c1:{request_id}"))


def post_headers(aioclient_mock: AiohttpClientMocker) -> list[dict[str, str]]:
    return [headers for method, _url, _body, headers in aioclient_mock.mock_calls if method == "POST"]


async def test_next_bill_due_and_my_balance(hass: HomeAssistant, mock_api, config_entry: MockConfigEntry) -> None:
    await setup_integration(hass, config_entry)

    bill = hass.states.get(NEXT_BILL)
    assert bill.state == "2026-11-22"
    assert bill.attributes["status"] == "pending"
    assert bill.attributes["due_id"] == "d1"
    assert bill.attributes["bill_id"] == "b-d1"
    assert bill.attributes["name"] == "Rent"
    assert bill.attributes["amount_minor"] == 120000
    assert bill.attributes["amount"] == 1200.0
    assert bill.attributes["currency"] == "EUR"
    assert bill.attributes["payer"] == "Anna"
    assert [due["name"] for due in bill.attributes["dues"]] == ["Rent", "Internet"]
    # A paused bill has no next due date.
    assert [(b["name"], b["due_on"]) for b in bill.attributes["upcoming"]] == [
        ("Rent", "2026-12-22"),
        ("Internet", "2026-12-24"),
    ]

    balance = hass.states.get(BALANCE)
    assert float(balance.state) == -12.5
    assert balance.attributes["unit_of_measurement"] == "EUR"
    assert balance.attributes["balance_minor"] == -1250


async def test_with_nothing_pending_the_next_bill_is_the_earliest_upcoming_one(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    aioclient_mock.get(f"{CIRCLE_URL}/bill-dues", json=page([]))
    aioclient_mock.get(
        f"{CIRCLE_URL}/bills", json=page([bill("b1", "Rent", "2026-12-01"), bill("b2", "Gym", "2026-11-27", 2999)])
    )
    register_api(aioclient_mock)
    await setup_integration(hass, config_entry)

    state = hass.states.get(NEXT_BILL)
    assert state.state == "2026-11-27"
    assert state.attributes["status"] == "upcoming"
    assert state.attributes["due_id"] is None
    assert state.attributes["bill_id"] == "b2"
    assert state.attributes["name"] == "Gym"
    assert state.attributes["amount"] == 29.99
    assert state.attributes["payer"] == "Ben"
    assert state.attributes["dues"] == []


async def test_the_money_sensors_name_payers_without_a_selected_household(
    hass: HomeAssistant, mock_api, config_entry: MockConfigEntry
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, title="Flat", unique_id="c1", data=dict(config_entry.data), options={})
    await setup_integration(hass, entry)

    assert hass.states.get(NEXT_BILL).attributes["payer"] == "Anna"


async def test_a_key_without_money_read_leaves_the_money_sensors_unavailable(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    register_api(aioclient_mock, old_key=True)
    await setup_integration(hass, config_entry)

    assert hass.states.get(NEXT_BILL).state == STATE_UNAVAILABLE
    assert hass.states.get(BALANCE).state == STATE_UNAVAILABLE


async def test_calendar_and_money_are_read_every_five_minutes(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_api,
    config_entry: MockConfigEntry,
) -> None:
    await setup_integration(hass, config_entry)
    coordinator = config_entry.runtime_data

    await coordinator.async_refresh()
    assert len(requested(aioclient_mock, "/dashboard")) == 1
    assert len(requested(aioclient_mock, "/bill-dues")) == 1
    # The rest is read on every poll.
    assert len(requested(aioclient_mock, "/notifications")) == 2

    freezer.tick(timedelta(minutes=5))
    await coordinator.async_refresh()
    assert len(requested(aioclient_mock, "/dashboard")) == 2
    assert len(requested(aioclient_mock, "/bill-dues")) == 2


async def test_a_failed_slow_read_keeps_the_last_values_and_retries_on_the_next_poll(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    coordinator = config_entry.runtime_data
    coordinator.async_invalidate_money()

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}/dashboard", status=429, json={"error": {"code": "too_many_requests"}})
    aioclient_mock.get(f"{CIRCLE_URL}/bill-dues", status=404, json={"error": {"code": "not_found"}})
    register_api(aioclient_mock)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get(BALANCE).state == "-12.50"
    assert hass.states.get(NEXT_BILL).state == "2026-11-22"
    assert hass.states.get("calendar.flat").state != "unavailable"

    await coordinator.async_refresh()
    assert len(requested(aioclient_mock, "/dashboard")) == 2


async def test_a_money_write_during_a_slow_read_is_not_hidden_by_it(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    coordinator = config_entry.runtime_data
    coordinator.async_invalidate_money()

    async def written_meanwhile(method, url, data):
        # A money action lands while this read is under way, so what it read may predate the write.
        coordinator.async_invalidate_money()
        return AiohttpClientMockResponse(method, url, json=dashboard())

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}/dashboard", side_effect=written_meanwhile)
    register_api(aioclient_mock)
    await coordinator.async_refresh()
    await coordinator.async_refresh()

    assert len(requested(aioclient_mock, "/dashboard")) == 2


async def test_book_a_bill_due_by_name_with_another_amount(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    aioclient_mock.post(f"{CIRCLE_URL}/bill-dues/d1/book", json={"data": BILL_DUES[0]})
    aioclient_mock.post(f"{CIRCLE_URL}/bill-dues/d2/skip", json={"data": BILL_DUES[1]})
    await setup_integration(hass, config_entry)

    await hass.services.async_call(
        DOMAIN, "book_bill_due", {"bill": " rent ", "amount": 1180.5, "request_id": "rent-11"}, blocking=True
    )
    await hass.services.async_call(DOMAIN, "skip_bill_due", {"entity_id": NEXT_BILL, "bill": "d2"}, blocking=True)
    await hass.async_block_till_done()

    assert writes(aioclient_mock) == [
        ("POST", f"{CIRCLE_URL}/bill-dues/d1/book", {"amount_minor": 118050}),
        ("POST", f"{CIRCLE_URL}/bill-dues/d2/skip", None),
    ]
    assert post_headers(aioclient_mock)[0]["Idempotency-Key"] == idempotency_key("book_bill_due", "rent-11")
    assert "Idempotency-Key" not in post_headers(aioclient_mock)[1]
    # A write reads the money again at once rather than within five minutes.
    assert len(requested(aioclient_mock, "/dashboard")) > 1


async def test_a_bill_with_several_pending_dues_needs_the_due_id(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    rent = [bill_due("d1", "Rent", "2026-10-22"), {**bill_due("d3", "Rent", "2026-11-22"), "bill_id": "b-d1"}]
    aioclient_mock.get(f"{CIRCLE_URL}/bill-dues", json=page(rent))
    aioclient_mock.post(f"{CIRCLE_URL}/bill-dues/d3/skip", json={"data": rent[1]})
    register_api(aioclient_mock)
    await setup_integration(hass, config_entry)

    for wanted in ("Rent", "b-d1"):
        with pytest.raises(ServiceValidationError) as err:
            await hass.services.async_call(DOMAIN, "skip_bill_due", {"bill": wanted}, blocking=True)
        assert err.value.translation_key == "bill_due_ambiguous"

    await hass.services.async_call(DOMAIN, "skip_bill_due", {"bill": "d3"}, blocking=True)
    assert writes(aioclient_mock) == [("POST", f"{CIRCLE_URL}/bill-dues/d3/skip", None)]


async def test_an_unknown_bill_is_refused(hass: HomeAssistant, mock_api, config_entry: MockConfigEntry) -> None:
    await setup_integration(hass, config_entry)

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "skip_bill_due", {"bill": "Gym"}, blocking=True)

    assert err.value.translation_key == "bill_due_not_found"


async def test_record_an_expense_split_equally(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    aioclient_mock.post(f"{CIRCLE_URL}/expenses", status=201, json={"data": {"id": "x1"}})
    await setup_integration(hass, config_entry)

    answer = await hass.services.async_call(
        DOMAIN,
        "record_expense",
        {"description": "Pizza", "amount": 24.9, "paid_by": "anna", "request_id": "pizza-1"},
        blocking=True,
        return_response=True,
    )
    await hass.services.async_call(
        DOMAIN,
        "record_expense",
        {
            "description": "Sushi",
            "amount": 1200,
            "currency": "JPY",
            "paid_by": "u2",
            "split_with": ["Ben"],
            "spent_on": "2026-11-20",
        },
        blocking=True,
    )

    assert answer == {"expense_id": "x1"}
    posts = [(body, headers) for method, url, body, headers in aioclient_mock.mock_calls if method == "POST"]
    assert posts[0][0] == {
        "description": "Pizza",
        "amount_minor": 2490,
        "spent_on": "2026-11-24",
        "paid_by_user_id": "u1",
        "split_method": "equal",
        "participants": [{"user_id": "u1"}, {"user_id": "u2"}],
    }
    # Namespaced, so the same request_id given to another action is another request.
    assert posts[0][1]["Idempotency-Key"] == idempotency_key("record_expense", "pizza-1")
    assert posts[1][0] == {
        "description": "Sushi",
        "amount_minor": 1200,
        "currency": "JPY",
        "spent_on": "2026-11-20",
        "paid_by_user_id": "u2",
        "split_method": "equal",
        "participants": [{"user_id": "u2"}],
    }
    assert "Idempotency-Key" not in posts[1][1]


async def test_record_a_settlement(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api, config_entry: MockConfigEntry
) -> None:
    aioclient_mock.post(f"{CIRCLE_URL}/settlements", status=201, json={"data": {"id": "s1"}})
    await setup_integration(hass, config_entry)

    answer = await hass.services.async_call(
        DOMAIN,
        "record_settlement",
        {"paid_by": "Ben", "paid_to": "u1", "amount": 20, "note": "Pizza", "request_id": "pizza-1"},
        blocking=True,
        return_response=True,
    )

    assert answer == {"settlement_id": "s1"}
    assert writes(aioclient_mock) == [
        (
            "POST",
            f"{CIRCLE_URL}/settlements",
            {"from_user_id": "u2", "to_user_id": "u1", "amount_minor": 2000, "note": "Pizza"},
        )
    ]
    assert post_headers(aioclient_mock)[0]["Idempotency-Key"] == idempotency_key("record_settlement", "pizza-1")


async def test_money_in_an_unknown_currency_is_refused(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    # A key that may not read the balances, on a circle that does not name its currency.
    aioclient_mock.get(f"{BASE_URL}/dashboard", json=dashboard(net_minor=None))
    aioclient_mock.get(CIRCLE_URL, json={"data": {"id": "c1", "name": "Flat"}})
    register_api(aioclient_mock)
    await setup_integration(hass, config_entry)

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "record_settlement", {"paid_by": "Ben", "paid_to": "Anna", "amount": 20}, blocking=True
        )

    assert err.value.translation_key == "currency_unknown"
    assert writes(aioclient_mock) == []


async def test_an_unknown_member_is_refused(hass: HomeAssistant, mock_api, config_entry: MockConfigEntry) -> None:
    await setup_integration(hass, config_entry)

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "record_expense", {"description": "Pizza", "amount": 10, "paid_by": "Carla"}, blocking=True
        )

    assert err.value.translation_key == "member_not_found"


async def test_the_slow_read_reports_a_refused_dashboard_until_it_is_fixed(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    config_entry: MockConfigEntry,
) -> None:
    aioclient_mock.get(f"{BASE_URL}/dashboard", status=403, json=scope_error("dashboard:read"))
    register_api(aioclient_mock)
    await setup_integration(hass, config_entry)
    coordinator = config_entry.runtime_data
    issue_id = f"missing_scopes_{config_entry.entry_id}"

    # Past the Repair's first minutes the slow part is read every five minutes again, and in between the cached
    # read still names what it lacked.
    for minutes in (11, 1):
        freezer.tick(timedelta(minutes=minutes))
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
        assert issue is not None
        assert "dashboard:read" in issue.translation_placeholders["scopes"]
