"""Small async client for the Homebears REST API v1."""

from __future__ import annotations

from datetime import date
from typing import Any
from urllib.parse import quote

from aiohttp import ClientError, ClientResponse, ClientSession, ClientTimeout

PER_PAGE = 100
# 500 items is the largest list Homebears allows; this bounds a paging loop a broken server could keep going.
MAX_PAGES = 50
TIMEOUT = ClientTimeout(total=20)

type Json = dict[str, Any]


class HomebearsError(Exception):
    """Base error of the Homebears client."""


class HomebearsConnectionError(HomebearsError):
    """Homebears could not be reached or failed on its side (5xx); worth retrying."""


class HomebearsAuthError(HomebearsError):
    """The key is missing, wrong, expired or revoked."""


class HomebearsApiError(HomebearsError):
    """Homebears refused the request (4xx); `message` is the API's own explanation."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class HomebearsScopeError(HomebearsApiError):
    """The key lacks the scope this request needs."""

    def __init__(self, message: str, required_scope: str | None) -> None:
        super().__init__(403, "insufficient_scope", message)
        self.required_scope = required_scope


class HomebearsClient:
    """Talks to one Homebears API base URL with one personal API key."""

    def __init__(self, session: ClientSession, base_url: str, api_key: str) -> None:
        self._session = session
        self._base_url = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}

    async def get_circles(self) -> list[Json]:
        return await self._get_all("/circles")

    async def get_households(self, circle_id: str) -> list[Json]:
        return await self._get_all(_path("circles", circle_id, "households"))

    async def get_members(self, circle_id: str) -> list[Json]:
        return await self._get_all(_path("circles", circle_id, "members"))

    async def get_shopping_lists(self, circle_id: str) -> list[Json]:
        return await self._get_all(_path("circles", circle_id, "shopping-lists"))

    async def get_items(self, circle_id: str, list_id: str) -> list[Json]:
        return await self._get_all(self._items(circle_id, list_id))

    async def add_item(
        self, circle_id: str, list_id: str, name: str, quantity: str | None = None, op_id: str | None = None
    ) -> Json:
        body = {"name": name, "quantity": quantity, "op_id": op_id}
        return await self._request(
            "POST", self._items(circle_id, list_id), {k: v for k, v in body.items() if v is not None}
        )

    async def update_item(self, circle_id: str, list_id: str, item_id: str, fields: Json) -> Json:
        return await self._request("PATCH", self._items(circle_id, list_id) + _path(item_id), fields)

    async def set_item_checked(self, circle_id: str, list_id: str, item_id: str, checked: bool) -> Json:
        action = "check" if checked else "uncheck"
        return await self._request("POST", self._items(circle_id, list_id) + _path(item_id, action))

    async def delete_item(self, circle_id: str, list_id: str, item_id: str) -> None:
        await self._request("DELETE", self._items(circle_id, list_id) + _path(item_id))

    async def get_chores(self, circle_id: str, household_id: str) -> list[Json]:
        return await self._get_all(self._household(circle_id, household_id) + _path("cleaning-tasks"))

    async def get_open_occurrences(self, circle_id: str, household_id: str, first: date, last: date) -> list[Json]:
        """Open chores due from `first` to `last`, both included (the API allows at most 62 days)."""
        return await self._get_all(
            self._household(circle_id, household_id) + _path("occurrences"),
            {"status": "open", "from": first.isoformat(), "to": last.isoformat()},
        )

    async def complete_occurrence(
        self, circle_id: str, household_id: str, occurrence_id: str, credited_user_id: str | None = None
    ) -> Json:
        return await self._request(
            "POST",
            self._household(circle_id, household_id) + _path("occurrences", occurrence_id, "complete"),
            _credit(credited_user_id),
        )

    async def complete_on_demand_chore(
        self, circle_id: str, household_id: str, chore_id: str, credited_user_id: str | None = None
    ) -> Json:
        return await self._request(
            "POST",
            self._household(circle_id, household_id) + _path("cleaning-tasks", chore_id, "complete"),
            _credit(credited_user_id),
        )

    async def get_pantry(self, circle_id: str) -> list[Json]:
        return await self._get_all(_path("circles", circle_id, "pantry"))

    async def add_pantry_item(self, circle_id: str, name: str, stock: Json | None = None) -> Json:
        """Adds a grocery, or sets the given stock on the one the pantry has under any spelling."""
        return await self._request("POST", _path("circles", circle_id, "pantry"), {"name": name, **(stock or {})})

    async def consume_pantry_item(self, circle_id: str, item_id: str, amount: float | None = None) -> Json:
        body = {} if amount is None else {"amount": amount}
        return await self._request("POST", _path("circles", circle_id, "pantry", item_id, "consume"), body)

    async def restock_pantry_item(
        self, circle_id: str, item_id: str, amount: float | None = None, quantity: float | None = None
    ) -> Json:
        body = {"quantity": quantity} if quantity is not None else ({} if amount is None else {"amount": amount})
        return await self._request("POST", _path("circles", circle_id, "pantry", item_id, "restock"), body)

    @staticmethod
    def _items(circle_id: str, list_id: str) -> str:
        return _path("circles", circle_id, "shopping-lists", list_id, "items")

    @staticmethod
    def _household(circle_id: str, household_id: str) -> str:
        return _path("circles", circle_id, "households", household_id)

    async def _get_all(self, path: str, params: dict[str, str] | None = None) -> list[Json]:
        rows: list[Json] = []
        page = 1
        while page <= MAX_PAGES:
            body = await self._request(
                "GET", path, params={**(params or {}), "page": str(page), "per_page": str(PER_PAGE)}
            )
            data = body.get("data")
            if not isinstance(data, list):
                raise HomebearsApiError(200, "unexpected_response", f"{path} did not answer with a list")
            rows.extend(data)
            if page >= ((body.get("meta") or {}).get("last_page") or page):
                return rows
            page += 1
        raise HomebearsApiError(200, "too_many_pages", f"{path} has more than {MAX_PAGES} pages")

    async def _request(
        self, method: str, path: str, json: Json | None = None, params: dict[str, str] | None = None
    ) -> Json:
        try:
            async with self._session.request(
                method, self._base_url + path, headers=self._headers, json=json, params=params, timeout=TIMEOUT
            ) as response:
                return await _read(response)
        except (ClientError, TimeoutError) as err:
            raise HomebearsConnectionError(str(err) or type(err).__name__) from err


async def _read(response: ClientResponse) -> Json:
    if response.status == 204:
        return {}
    if response.status >= 500:
        raise HomebearsConnectionError(f"Homebears answered {response.status}")
    try:
        body = await response.json(content_type=None)
    except ValueError:
        body = None
    if response.status < 400:
        return body if isinstance(body, dict) else {}

    error = (body.get("error") if isinstance(body, dict) else None) or {}
    code = error.get("code") or ""
    message = error.get("message") or f"HTTP {response.status}"
    if response.status == 401:
        raise HomebearsAuthError(message)
    if code == "insufficient_scope":
        raise HomebearsScopeError(message, (error.get("details") or {}).get("required_scope"))
    raise HomebearsApiError(response.status, code, message)


def _credit(credited_user_id: str | None) -> Json:
    return {"credited_user_id": credited_user_id} if credited_user_id else {}


def _path(*segments: str) -> str:
    """Each segment encoded on its own, so an id from a service call cannot reach another endpoint."""
    return "".join("/" + quote(segment, safe="") for segment in segments)
