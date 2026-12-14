# Homebears for Home Assistant

[![HACS Default](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://hacs.xyz)
[![Validate](https://github.com/fuerst-one/homebears-ha/actions/workflows/validate.yml/badge.svg)](https://github.com/fuerst-one/homebears-ha/actions/workflows/validate.yml)

Brings your [Homebears](https://homebears.app) shopping lists, chores, pantry, meals, calendar, money and
notifications into Home Assistant:

- every shopping list you pick becomes a **to-do list** (add, tick off, rename, remove items; works with the
  to-do card, Assist and automations) and an **open items** sensor,
- every household you pick gets a **chores to-do list** (tick a chore off to complete it), **chores open today**,
  **chores this week** and **chores overdue** sensors, and **breakfast**, **lunch** and **dinner** sensors with
  today's meal plan,
- the circle gets a **calendar**, **next bill due**, **my balance**, **unread notifications** and **members** sensors,
  and an event for every new notification,
- the pantry gets **low stock**, **expiring** and **items** sensors, and an event when something runs low,
- actions for buttons, voice and automations: `homebears.add_shopping_item`; `homebears.complete_chore` (tick off the
  laundry when the washer finishes, the vacuuming when the robot docks), `skip_chore`, `claim_chore`;
  `homebears.add_pantry_item`, `consume_pantry_item`, `restock_pantry_item` (one coffee pod less per brew),
  `add_low_stock_to_shopping_list`; `homebears.add_week_to_shopping_list`, `set_meal_cooked`;
  `homebears.book_bill_due`, `skip_bill_due`, `record_expense`, `record_settlement`; and
  `homebears.mark_notifications_read`.

You never have to look up an id: setup lists your circles, lists and households from the API.

## Installation

### HACS (recommended)

[![Open your Home Assistant instance and open the Homebears repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=fuerst-one&repository=homebears-ha&category=integration)

1. In HACS, search for **Homebears** (or use the button above).
2. Download it and restart Home Assistant.

If Homebears doesn't show up in the search (for example on an older HACS version), add it as a custom repository
instead: HACS → ⋮ → **Custom repositories** → add `https://github.com/fuerst-one/homebears-ha`, type
**Integration**, then continue with step 2.

### Manually

Copy `custom_components/homebears` into your Home Assistant `config/custom_components/` folder and restart.

## Setup

1. In the Homebears app go to **Settings → Integrations → Home Assistant**
   ([my.homebears.app/settings/integrations](https://my.homebears.app/settings/integrations)) and create the key there:
   it gets every scope below. Or create a key of your own under **Settings → Integrations → API keys**, restricted to
   your circle, with the scopes you need:

   | For                                                                       | Scope                 |
   | ------------------------------------------------------------------------- | --------------------- |
   | Shopping lists: to-do list, sensor, `add_shopping_item`                  | `shopping:write`      |
   | Shopping lists, read only (sensor and to-do list view)                    | `shopping:read`       |
   | Chores to-do list and sensors, `complete_chore`, `skip_chore`, `claim_chore` | `cleaning:write`   |
   | Chores sensors only                                                       | `cleaning:read`       |
   | Listing your households during setup, the members sensor, bill payers' names | `households:read`  |
   | Pantry sensors, low-stock event and the pantry actions                    | `pantry:write`        |
   | Pantry sensors only                                                       | `pantry:read`         |
   | `add_low_stock_to_shopping_list`                                          | `pantry:read` and `shopping:write` |
   | Meal sensors                                                              | `meals:read`          |
   | `add_week_to_shopping_list`                                               | `meals:read` and `shopping:write` |
   | `set_meal_cooked`                                                         | `meals:write` and `pantry:write` |
   | Calendar (chores, bills and meals in it need their own read scopes too)   | `calendar:read`       |
   | Next bill due and my balance sensors, the money actions                   | `money:write`         |
   | Money sensors only                                                        | `money:read`          |
   | Unread notifications sensor, notification event, `mark_notifications_read` | `notifications:write` |

   Everything: **`shopping:write`, `cleaning:write`, `pantry:write`, `households:read`, `meals:write`,
   `calendar:read`, `money:write`, `notifications:write`** (a write scope includes its read scope).
   The key (`hb_…`) is shown only once.

   A key made for v0.1 has only the first four. Home Assistant then shows a **repair** naming what is missing: open
   **Settings → Integrations → Home Assistant** in the app and tap **Allow new features**. The same key gets the new
   scopes; nothing changes in Home Assistant, and the new entities fill in within a minute.

2. **Settings → Devices & services → Add integration → Homebears.** Paste the key (leave the API address as is
   unless you run your own server; plain `http` is only accepted for addresses in your home network), pick the circle if the key reaches several, then tick the shopping lists and
   households to show and whether to add the calendar (on by default). Each circle is its own entry; change the
   selection later under **Configure**.

If the key is revoked or expires, Home Assistant shows a **re-authenticate** prompt on the entry; paste a new key there.

## Entities

Each shopping list, each household and the circle's pantry is a device. The pantry is on by default when the key may
read it; existing entries switch it on under **Configure**. In Homebears every household keeps its own pantry, and items
without a household are shared by the whole circle: the circle's pantry sensors count every item, each selected
household's pantry sensors its own and the shared ones.

| Entity                                | State                         | Attributes                                                                      |
| ------------------------------------- | ----------------------------- | ------------------------------------------------------------------------------- |
| `todo.<list>`                         | Open items                    | Items: name as summary, quantity as description, ticked items as completed      |
| `sensor.<list>_open_items`            | Open items                    | `name`, `checked_count`, `updated_at`                                           |
| `sensor.<household>_chores_open_today` | Chores due today, not done or skipped | `chores` (`occurrence_id`, `chore_id`, `name`, `icon`, `area`, `due_on`, `assignee`, `assignee_id`, `pool`), `names` (comma-separated) |
| `sensor.<household>_chores_this_week` | Open chores due this week (Monday to Sunday), including days already past | as above, by due date |
| `sensor.<household>_chores_overdue` | Open chores from before this week, up to 30 days back | as above, by due date |
| `sensor.<circle>_members` | Members of the circle | `members` (`id`, `name`); `id` is what `credited_user_id` takes |
| `sensor.<circle>_pantry_low_stock` | Items low or out | `items` (`id`, `name`, `quantity`, `unit`, `status`, `location`, `best_before`), `names` |
| `sensor.<circle>_pantry_expiring` | Items expiring within 3 days or expired | `items` (as above, plus `expiry`: `soon` or `expired`), `names` |
| `sensor.<circle>_pantry_items` | Everything in the pantry | `items` |
| `sensor.<household>_pantry_low_stock`, `_pantry_expiring`, `_pantry_items` | As above, for the household's own and the shared items | as above |
| `todo.<household>_chores` | Open chores due today or earlier (up to 30 days back), with their due date, plus the on-demand chores | Ticking one off completes it for the key's owner; adding, renaming and removing happen in the app |
| `sensor.<household>_breakfast`, `_lunch`, `_dinner` | Today's planned meal (recipe title or text); several dishes joined, e.g. `Lemon chicken + Honey carrots` (cut at 255 characters); unknown when nothing is planned | `date`, `dishes` (each with `id`, `title`, `recipe_id`, `cooked`: null until decided), `recipe_id` (the first dish's), `cooked` (true or false once every dish is decided alike, else null), `tomorrow` (tomorrow's titles) |
| `calendar.<circle>` | On during an event | The circle's calendar: subscribed calendars, plus chores, bills and meals if the key may read them. Can be switched off under **Configure** |
| `sensor.<circle>_next_bill_due` | The next bill to pay: the oldest due still waiting to be booked or skipped (a due exists from its due date on), else the date the next recurring bill falls due | `status` (`pending`: a due to book or skip, by its `due_id`; `upcoming`: no due yet, `due_id` is null), `bill_id`, `name`, `due_on`, `amount` (e.g. `39.99`), `amount_minor`, `currency`, `payer`, `payer_id`; `dues` lists all waiting ones, `upcoming` the bills to come |
| `sensor.<circle>_my_balance` | The key owner's balance in the circle's main currency, positive when the others owe them | `balance_minor` |
| `sensor.<circle>_unread_notifications` | The key owner's unread notifications of this circle | `notifications`: the newest 5 (`id`, `event`, `title`, `body`, `path`, `created_at`) |

When an item becomes low or runs out, the integration fires **`homebears_pantry_low_stock`** with `circle_id`,
`item_id`, `name`, `status` (`low` or `out`), `quantity`, `unit` and `household_id` (null for a shared item); once per item until it is restocked, and not for
what was already low when Home Assistant started.

For every notification that becomes unread, the integration fires **`homebears_notification`** with `circle_id`,
`notification_id`, `event` (e.g. `shopping.items_added`), `title`, `body`, `path` (in the app) and `created_at`; not
for what was already unread when Home Assistant started. Notifications that belong to no circle (account messages)
are not shown.

"Today" and "this week" are the household's own (its timezone in Homebears), not Home Assistant's. A chore's `pool` lists the members who may be credited with it (empty: anyone in the circle).

## Actions

### `homebears.add_shopping_item`

| Field       | Required | Description                                                                                                        |
| ----------- | -------- | ------------------------------------------------------------------------------------------------------------------ |
| `entity_id` | yes      | A Homebears to-do list, e.g. `todo.groceries`                                                                      |
| `item`      | yes      | What to buy                                                                                                        |
| `quantity`  | no       | Free text: `2`, `500 g`                                                                                            |
| `op_id`     | no       | Makes the call safe to repeat: Homebears applies the same id once within 24 hours (`[A-Za-z0-9._:-]`, at most 64) |

`todo.add_item` works too (its `description` becomes the quantity); use this action when you want `op_id`.

```yaml
# A button that adds milk; a double press within the same minute adds it once.
- action: homebears.add_shopping_item
  data:
    entity_id: todo.groceries
    item: Milk
    op_id: "ha-milk-{{ now().strftime('%Y%m%d%H%M') }}"
```

### `homebears.complete_chore`

| Field              | Required                  | Description                                                                                          |
| ------------------ | ------------------------- | ---------------------------------------------------------------------------------------------------- |
| `entity_id`        | if several households     | One of the household's chores sensors, e.g. `sensor.<household>_chores_open_today`                   |
| `chore`            | this or `occurrence_id`   | The chore's name (any case) or id                                                                    |
| `occurrence_id`    | this or `chore`           | One occurrence, e.g. from the sensor's `chores` attribute                                            |
| `credited_user_id` | no                        | The member who gets the points (default: the key's owner)                                            |

By `chore`, a **scheduled** chore completes today's open occurrence and fails with a clear message if there is none
(already done, skipped or not due today); to tick off an overdue or later one, pass its `occurrence_id` from the
this-week or overdue sensor. An **on-demand** chore (no schedule) is logged as done now.

The action answers `{"completed": true, "occurrence_id": …}` (`null` for an on-demand chore). In a script with
`continue_on_error: true`, a `response_variable` that stays undefined tells you it failed:

```yaml
- action: homebears.complete_chore
  data:
    occurrence_id: "{{ occurrence_id }}"
  response_variable: done
  continue_on_error: true
- if: "{{ done is not defined }}"
  then:
    - action: notify.notify
      data:
        message: Homebears did not tick it off.
```

```yaml
# Tick off today's vacuuming when the robot docks.
automation:
  - alias: "Homebears: vacuuming done"
    triggers:
      - trigger: state
        entity_id: vacuum.robot
        from: [cleaning, returning]
        to: docked
    actions:
      - action: homebears.complete_chore
        continue_on_error: true # nothing to do when it is not due today
        data:
          chore: Vacuum the living room

  - alias: "Homebears: laundry done"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.washing_machine_power
        below: 5
        for: "00:02:00"
    actions:
      - action: homebears.complete_chore
        data:
          chore: Hang up the laundry
```

### `homebears.skip_chore` and `homebears.claim_chore`

The same target as `complete_chore`: `entity_id` (any entity of the household, optional with one household), and
`chore` (name or id: today's open occurrence) or `occurrence_id`. Skipping awards and deducts nothing; claiming takes
an unassigned chore for the key's owner. They answer `{"skipped": true, "occurrence_id": …}` or
`{"claimed": true, "occurrence_id": …}`.

### Pantry actions

`homebears.add_pantry_item` (`item`, optional `quantity`, `unit`, `low_threshold`, `location`, `best_before`) adds a
grocery, or sets that stock on the one the pantry already has under any spelling. `homebears.consume_pantry_item`
(`item`, `amount` default 1) and `homebears.restock_pantry_item` (`item`, `amount` default 1 or `quantity` to set it)
find the item by name (ignoring case) or id. `entity_id` is any of the pantry's sensors, optional when only one pantry
is set up: a household's pantry sensor adds to that household's pantry and finds its own item before a shared one,
the circle's adds a shared item and finds the shared one (else the one household's that has it; when several households
have it and none is shared, pick the household's sensor). Items without an amount are staples that are always at home; restocking one starts tracking it.

```yaml
automation:
  # One pod less per espresso.
  - alias: "Homebears: coffee brewed"
    triggers:
      - trigger: state
        entity_id: sensor.coffee_machine_status
        to: brewing
    actions:
      - action: homebears.consume_pantry_item
        data:
          item: Coffee pods

  # Tell the phones when something runs low.
  - alias: "Homebears: pantry running low"
    triggers:
      - trigger: event
        event_type: homebears_pantry_low_stock
    actions:
      - action: notify.family
        data:
          message: "{{ trigger.event.data.name }} is {{ 'out' if trigger.event.data.status == 'out' else 'running low' }}."
```

`homebears.add_low_stock_to_shopping_list` (`entity_id`: a Homebears to-do list, optional `request_id`, safe to
repeat as for the [money actions](#money-actions)) puts every
item that is low or out on that list, one line each: for a household's list what that household keeps, else every
pantry. It answers `{"added": n}`, and fails when nothing is low. Together with the low-stock event it makes the
classic automation:

```yaml
automation:
  - alias: "Homebears: low stock goes on the groceries"
    triggers:
      - trigger: event
        event_type: homebears_pantry_low_stock
    actions:
      - action: homebears.add_low_stock_to_shopping_list
        continue_on_error: true # someone may have restocked it meanwhile
        data:
          entity_id: todo.groceries
          request_id: "low-{{ trigger.event.data.item_id }}-{{ now().date() }}"
```

### Meal actions

| Action | Fields | Does |
| ------ | ------ | ---- |
| `homebears.add_week_to_shopping_list` | `entity_id` (a Homebears to-do list), `household` (any entity of the household; optional with one), `week_start` (default: this week), `request_id` | Puts the planned recipes' ingredients for the week on the list, scaled and merged, without optional ones and what the pantry has. Answers `{"added": n}`; with `request_id` a retry for the same list, household and week adds no line twice |
| `homebears.set_meal_cooked` | `entity_id` (any entity of the household, e.g. a meal sensor; optional with one), `slot` (`breakfast`, `lunch`, `dinner`), `date` (default today), `dish` (instead of `slot` and `date`: one dish's `id` from the sensor's `dishes`), `cooked` (default true) | Checks the meal off as cooked (a recipe uses up its ingredients from the pantry) or, with `cooked: false`, gives back what cooking used. With `slot`, every dish planned for it; with `dish`, only that one |

### Money actions

`entity_id` is any entity of the circle (optional with one circle). Amounts are decimals in the currency's main unit
(`24.90`), members are names or ids (see the members sensor). `request_id` makes a retry safe: repeat the call with
the same `request_id` and the same fields, and Homebears applies it once within 24 hours. Leave out what you left out
the first time; a default such as today's date may differ on a retry the next day. The same `request_id` given to
another action, or another circle, is another request.

| Action | Fields | Does |
| ------ | ------ | ---- |
| `homebears.book_bill_due` | `bill` (a `due_id`, or the bill's `bill_id` or name while only one due of it waits), `amount`, `spent_on`, `request_id` | Books the due as an expense, as in the app, optionally with another amount or date |
| `homebears.skip_bill_due` | `bill`, `request_id` | Skips the due: no expense |
| `homebears.record_expense` | `description`, `amount`, `currency` (default: the circle's), `paid_by`, `split_with` (default: everyone), `spent_on` (default today), `request_id` | Records an expense split equally. Answers `{"expense_id": …}` |
| `homebears.record_settlement` | `paid_by`, `paid_to`, `amount` (main currency), `note`, `request_id` | Records a payment between two members. Answers `{"settlement_id": …}` |

### `homebears.mark_notifications_read`

Marks every unread notification of the circle as read, or with `notification_id` (e.g. from the
`homebears_notification` event) just that one.

More automations for the new features are in [`examples/automations.yaml`](examples/automations.yaml).

## How it talks to Homebears

- **Polling**, once a minute (Homebears has no push for integrations yet). One poll costs one request for the lists,
  one per selected list, one for the households, one for the members (while a household is selected or the key may
  read money), three per selected household (chores due, on-demand chores, meals), one for the pantry and one for
  the notifications (up to five with more than 100 unread). The calendar's next week, the balance, the bill dues and
  the bills change rarely and cost three more requests every five minutes: right away after a money action, on the
  next poll after Homebears refused one of them for a moment, and on every poll for the first ten minutes of a
  missing-scope repair (so it clears within a minute of allowing the scope). A circle with two lists and two
  households comes to about 14 requests a minute, and at most 20 (during such a repair, with over 400 unread
  notifications), well inside the API limit of 120 a minute per key. After every change Home Assistant makes, it
  polls again right away.
- If the key loses a scope or a list is deleted in the app, only the affected entities become unavailable; the rest
  keeps working, and a missing scope shows up as a repair. Lists and households you untick under **Configure** are
  removed with their devices.
- Changes from the app show up in Home Assistant within about a minute; changes from Home Assistant show up in the
  app at once.
- Everything goes through the public [Homebears REST API](https://api.homebears.app/api/v1/openapi.json) as the
  key's owner: completed chores give that person the points, added items are theirs.

## Without the integration

[`examples/homebears.yaml`](examples/homebears.yaml) is a plain YAML package (`rest_command`, `rest` sensors, a
script and automations) that does the same with Home Assistant's built-in integrations, if you prefer not to
install anything. You fill in the ids yourself there.

## Development

```sh
python3.14 -m venv .venv && .venv/bin/pip install -r requirements_test.txt ruff
.venv/bin/python -m pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

CI runs the tests, `hassfest` and the HACS validation on every push. To release, bump `version` in
`custom_components/homebears/manifest.json` and publish a GitHub release tagged `v<version>`.

## License

MIT
