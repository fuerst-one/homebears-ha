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
CONF_CALENDAR: Final = "calendar"

# The calendar is shown unless switched off, also for entries set up before it existed.
DEFAULT_CALENDAR: Final = True

# One poll costs 1 request for the lists, 1 per selected list, 1 for the households, 1 for the members (while a
# household is selected or the key may read money), 3 per selected household (chores due, on-demand chores, meals),
# 1 for the pantry and 1 to 5 for the notifications; the API allows 120 requests a minute per key, shared with
# whatever else uses the key.
UPDATE_INTERVAL: Final = timedelta(seconds=60)
# The calendar's next week, the balance (both from one dashboard request), the bill dues and the bills change rarely:
# they are read every five minutes, after a money action, on the next poll after one of them was refused, and on
# every poll for the first minutes of a missing-scope Repair.
SLOW_UPDATE_INTERVAL: Final = timedelta(minutes=5)

APP_URL: Final = "https://my.homebears.app"

# Entity keys: translation keys and the suffix of each entity's unique id, which the actions resolve entities by.
OPEN_ITEMS: Final = "open_items"
CHORES_OPEN_TODAY: Final = "chores_open_today"
CHORES_THIS_WEEK: Final = "chores_this_week"
CHORES_OVERDUE: Final = "chores_overdue"
MEMBERS: Final = "members"
PANTRY_LOW_STOCK: Final = "pantry_low_stock"
PANTRY_EXPIRING: Final = "pantry_expiring"
PANTRY_ITEMS: Final = "pantry_items"
MEAL_SLOTS: Final = ("breakfast", "lunch", "dinner")
CHORES: Final = "chores"
CALENDAR: Final = "calendar"
NEXT_BILL_DUE: Final = "next_bill_due"
MY_BALANCE: Final = "my_balance"
UNREAD_NOTIFICATIONS: Final = "unread_notifications"

# Fired when a pantry item becomes low or runs out (not on the first poll, so a restart announces nothing).
EVENT_PANTRY_LOW_STOCK: Final = f"{DOMAIN}_pantry_low_stock"
# Fired per notification that became unread since the last poll (likewise not on the first poll).
EVENT_NOTIFICATION: Final = f"{DOMAIN}_notification"

# The Repair issue raised while the key lacks a scope a polled area needs.
ISSUE_MISSING_SCOPES: Final = "missing_scopes"
