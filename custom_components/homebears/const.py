"""Constants for the Homebears integration."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "homebears"

DEFAULT_BASE_URL: Final = "https://api.homebears.app/api/v1"

CONF_BASE_URL: Final = "base_url"
CONF_CIRCLE_ID: Final = "circle_id"
CONF_SHOPPING_LISTS: Final = "shopping_lists"
CONF_HOUSEHOLDS: Final = "households"
CONF_PANTRY: Final = "pantry"

# One poll costs 1 request for the lists, 1 per selected list, 1 for the households, 1 for the members, 1 per
# selected household and 1 for the pantry;
# the API allows 120 requests a minute per key, shared with whatever else uses the key.
UPDATE_INTERVAL: Final = timedelta(seconds=60)

# Entity keys: translation keys and the suffix of each entity's unique id, which the actions resolve entities by.
OPEN_ITEMS: Final = "open_items"
CHORES_OPEN_TODAY: Final = "chores_open_today"
CHORES_THIS_WEEK: Final = "chores_this_week"
CHORES_OVERDUE: Final = "chores_overdue"
MEMBERS: Final = "members"
PANTRY_LOW_STOCK: Final = "pantry_low_stock"
PANTRY_EXPIRING: Final = "pantry_expiring"
PANTRY_ITEMS: Final = "pantry_items"

# Fired when a pantry item becomes low or runs out (not on the first poll, so a restart announces nothing).
EVENT_PANTRY_LOW_STOCK: Final = f"{DOMAIN}_pantry_low_stock"
