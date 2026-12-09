"""Tests for the missing-scopes Repair issue."""

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.homebears.const import DOMAIN

from .conftest import register_api, requested, setup_integration


def missing_scopes_issue(hass: HomeAssistant, entry: MockConfigEntry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, f"missing_scopes_{entry.entry_id}")


async def test_a_key_with_the_four_old_scopes_gets_the_issue_and_keeps_working(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    register_api(aioclient_mock, old_key=True)
    await setup_integration(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    issue = missing_scopes_issue(hass, config_entry)
    assert issue is not None
    assert issue.translation_key == "missing_scopes"
    assert issue.translation_placeholders == {
        "circle": "Flat",
        "scopes": "calendar:read, meals:read, money:read, notifications:read",
    }
    assert issue.learn_more_url is None  # a self-hosted (test) server has no known app address
    assert hass.states.get("todo.groceries").state == "2"
    assert hass.states.get("sensor.home_chores_open_today").state == "2"


async def test_while_the_issue_is_new_calendar_and_money_are_read_on_every_poll(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    config_entry: MockConfigEntry,
) -> None:
    register_api(aioclient_mock, old_key=True)
    await setup_integration(hass, config_entry)
    coordinator = config_entry.runtime_data

    for minutes in (1, 9, 1):
        freezer.tick(timedelta(minutes=minutes))
        await coordinator.async_refresh()

    # At setup, a minute later and ten minutes in (five since the last read); not any more after that.
    assert len(requested(aioclient_mock, "/dashboard")) == 3


async def test_the_issue_clears_once_the_key_reads_everything(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    register_api(aioclient_mock, old_key=True)
    await setup_integration(hass, config_entry)
    assert missing_scopes_issue(hass, config_entry) is not None

    aioclient_mock.clear_requests()
    register_api(aioclient_mock)
    # Within the five minutes the calendar and money are otherwise cached for.
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert missing_scopes_issue(hass, config_entry) is None
    assert hass.states.get("sensor.home_dinner").state == "Lasagne"
    assert hass.states.get("sensor.flat_my_balance").state == "-12.50"


async def test_the_issue_outlasts_an_unload_but_not_a_removal(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> None:
    register_api(aioclient_mock, old_key=True)
    await setup_integration(hass, config_entry)

    # Unloaded for a reload or while Home Assistant stops: the key still lacks the scopes.
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert missing_scopes_issue(hass, config_entry) is not None

    assert await hass.config_entries.async_remove(config_entry.entry_id)

    assert missing_scopes_issue(hass, config_entry) is None
