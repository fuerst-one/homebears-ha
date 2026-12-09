"""A Homebears shopping list as a Home Assistant to-do list, the item's quantity as its description; and each
household's chores due by today plus its on-demand chores as a to-do list to tick off."""

from __future__ import annotations

from datetime import date
from typing import Any

from homeassistant.components.todo import TodoItem, TodoItemStatus, TodoListEntity, TodoListEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import HomebearsApiError, Json
from .const import CHORES, DOMAIN
from .coordinator import HomebearsConfigEntry, HomebearsCoordinator, Household, ShoppingList
from .entity import HouseholdEntity, ShoppingListEntity
from .errors import raise_for_homebears

PARALLEL_UPDATES = 0

NOT_FOUND = 404


async def async_setup_entry(
    hass: HomeAssistant, entry: HomebearsConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    data = entry.runtime_data.data
    async_add_entities(
        [
            *(HomebearsTodoList(entry.runtime_data, shopping_list) for shopping_list in data.shopping_lists.values()),
            *(ChoresTodoList(entry.runtime_data, household) for household in data.households.values()),
        ]
    )


class HomebearsTodoList(ShoppingListEntity, TodoListEntity):
    _attr_name = None
    _attr_translation_key = "shopping_list"
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    )

    def __init__(self, coordinator: HomebearsCoordinator, shopping_list: ShoppingList) -> None:
        super().__init__(coordinator, shopping_list, None)

    @property
    def todo_items(self) -> list[TodoItem] | None:
        if not self.available:
            return None
        return [_to_todo_item(item) for item in self.shopping_list.items]

    async def async_create_todo_item(self, item: TodoItem) -> None:
        client, circle_id = self.coordinator.client, self.coordinator.circle_id
        try:
            async with raise_for_homebears():
                await client.add_item(circle_id, self.list_id, item.summary or "", quantity=item.description or None)
        finally:
            await self.coordinator.async_request_refresh()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        current = next((i for i in self.todo_items or [] if i.uid == item.uid), None)
        if current is None or item.uid is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="item_not_found",
                translation_placeholders={"item": item.summary or item.uid or ""},
            )
        fields: dict[str, Any] = {}
        if item.summary != current.summary:
            fields["name"] = item.summary
        if item.description != current.description:
            fields["quantity"] = item.description or None
        client, circle_id = self.coordinator.client, self.coordinator.circle_id
        try:
            async with raise_for_homebears():
                if fields:
                    await client.update_item(circle_id, self.list_id, item.uid, fields)
                if item.status != current.status:
                    checked = item.status == TodoItemStatus.COMPLETED
                    await client.set_item_checked(circle_id, self.list_id, item.uid, checked)
        finally:
            await self.coordinator.async_request_refresh()

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        client, circle_id = self.coordinator.client, self.coordinator.circle_id
        try:
            async with raise_for_homebears():
                for uid in uids:
                    try:
                        await client.delete_item(circle_id, self.list_id, uid)
                    except HomebearsApiError as err:
                        # Someone removed it in the app since the last poll: what was asked for is done.
                        if err.status != NOT_FOUND:
                            raise
        finally:
            await self.coordinator.async_request_refresh()


def _to_todo_item(item: dict[str, Any]) -> TodoItem:
    return TodoItem(
        uid=item["id"],
        summary=item.get("name") or "",
        status=TodoItemStatus.COMPLETED if item.get("checked_at") else TodoItemStatus.NEEDS_ACTION,
        description=item.get("quantity") or None,
    )


class ChoresTodoList(HouseholdEntity, TodoListEntity):
    """Open chores due by today (with their due day) and the on-demand chores; ticking one off completes it for the
    key's owner. Chores are planned in the app: no adding, renaming or removing here."""

    _attr_translation_key = CHORES
    _attr_supported_features = TodoListEntityFeature.UPDATE_TODO_ITEM

    def __init__(self, coordinator: HomebearsCoordinator, household: Household) -> None:
        super().__init__(coordinator, household, CHORES)

    @property
    def todo_items(self) -> list[TodoItem] | None:
        if not self.available:
            return None
        return [
            *(_occurrence_item(occurrence) for occurrence in self.household.due_by_today),
            *(
                TodoItem(uid=c["id"], summary=c.get("name") or "", status=TodoItemStatus.NEEDS_ACTION)
                for c in self.household.on_demand_chores
            ),
        ]

    async def async_update_todo_item(self, item: TodoItem) -> None:
        current = next((i for i in self.todo_items or [] if i.uid == item.uid), None)
        if current is None or item.uid is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="item_not_found",
                translation_placeholders={"item": item.summary or item.uid or ""},
            )
        if (item.summary, item.description, item.due) != (current.summary, current.description, current.due) or (
            item.status != TodoItemStatus.COMPLETED
        ):
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="chore_only_completes")
        client, circle_id = self.coordinator.client, self.coordinator.circle_id
        on_demand = {c["id"] for c in self.household.on_demand_chores}
        try:
            async with raise_for_homebears():
                if item.uid in on_demand:
                    await client.complete_on_demand_chore(circle_id, self.household_id, item.uid)
                else:
                    await client.complete_occurrence(circle_id, self.household_id, item.uid)
        finally:
            await self.coordinator.async_request_refresh()


def _occurrence_item(occurrence: Json) -> TodoItem:
    due_on = occurrence.get("due_on")
    return TodoItem(
        uid=occurrence["id"],
        summary=(occurrence.get("task") or {}).get("name") or "",
        status=TodoItemStatus.NEEDS_ACTION,
        due=date.fromisoformat(due_on) if due_on else None,
        description=(occurrence.get("assignee") or {}).get("name"),
    )
