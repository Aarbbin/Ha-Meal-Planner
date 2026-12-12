# Meal Planner for Home Assistant

Keep your recipes in Home Assistant, pick the week's meals, and show them on your dashboard
with ingredients and step-by-step instructions.

- **Meals** page in the sidebar: add recipes by hand, from a **HelloFresh link** (or any recipe website),
  or from a **photo of a HelloFresh recipe card**; edit and delete them.
- **Weekly list**: meals aren't tied to days. Every week (Sunday 17:00 by default) the list resets,
  the dashboard card shows your saved recipes to tick, and **Done** confirms the week.
- **Dashboard card** (`custom:meal-plan-card`) is included and added to your dashboard resources automatically.
- Everything is saved in `.storage/meal_planner`, so normal HA backups include it.

## Install with HACS

1. HACS → ⋮ → **Custom repositories** → add this repository's URL, type **Integration**.
2. Install **Meal Planner** and restart Home Assistant.
3. **Settings → Devices & services → Add integration → Meal Planner.**
4. Add the card to a dashboard:
   ```yaml
   type: custom:meal-plan-card
   ```
   The integration adds the card to your dashboard resources for you. After installing or updating, refresh the browser once
   (in the mobile app: Settings → Companion app → Troubleshooting → Reset frontend cache).
   If your dashboard resources are managed in YAML, add it yourself: `url: /meal_planner_static/meal-plan-card.js`, `type: module`.

Updates appear in HACS like any other integration and update the card too. After updating and restarting,
the Meals page and the card notice the new version and refresh themselves once.

**Manual install:** copy `custom_components/meal_planner` into your HA `config/custom_components/` and restart.

Needs Home Assistant 2025.8 or newer.

### Options
*Settings → Devices & services → Meal Planner → Configure*
- **Weekly reset day / time**: when the week's list is cleared (default Sunday 17:00). If Home Assistant
  was off at that time, the reset happens when it starts. Changing this never clears the current week.
- **AI for photo import**: which AI Task entity reads card photos.

## How a week works

1. At the reset time, this week's meals are cleared (they're remembered as *last week*) and the status becomes `planning`.
   The event `meal_planner_week_reset` fires, which you can use in automations (for example a phone notification).
2. On the card, tick the saved recipes you want and press **Done**. The status becomes `planned`.
3. During the week you can open each meal for its ingredients and method, and tick meals off as cooked.

## Adding recipes

Open **Meals** in the sidebar.
- **Type it in**: name, times, servings, tags, ingredients (one per line, like `200 g rice`), steps (one per line).
- **Import link**: in the HelloFresh app, open a recipe and tap **Share** to get its link; paste it.
  It reads the page's schema.org recipe data (name, photo, times, ingredients, steps). Importing the same link again refreshes that recipe.
  **Gousto** links (`gousto.co.uk/cookbook/recipes/...`) work too: they're read from Gousto's recipe API, with the
  2-person amounts (amounts for 4 people are shown in [brackets] in the steps).
- **Photos of a recipe card**: add the front and the back. They're uploaded to *Media → My media* and read by your AI.
  This needs an AI Task entity that can see images (OpenAI, Google Gemini, Anthropic, or Ollama with a vision model).
  Tap **Add photos** for each side (camera or gallery), then press **Read recipe**.
  The dish photo is cut out of whichever side shows it and used as the recipe's picture
  (photos live in `config/meal_planner_images`). Check the result: the AI can misread a card.
- **Change photo** on any recipe uploads your own picture. **☆** marks a recipe as a favourite;
  favourites come first in the Meals page and on the card's tick list.

## Entities

| Entity | State | Attributes |
|---|---|---|
| `sensor.meal_plan` | meals chosen this week | `status` (`planning`/`planned`), `week_start`, `next_reset`, `confirmed_at`, `updated`, `meals`: full recipes, each with `cooked` |
| `sensor.meal_planner_recipes` | number of recipes | `recipes`: `[{id, name, image, description, tags, total_time, meal_type, favourite}]`, `last_week`: recipe ids |

The large attributes are kept out of the recorder database.

A recipe:
```json
{"id": "a1b2c3d4e5f6", "name": "Creamy Tuscan Chicken", "meal_type": "dinner", "image": "https://…",
 "description": "…", "prep_time": 10, "total_time": 35, "servings": 2, "tags": ["Italian"],
 "source": "hellofresh", "source_url": "https://…",
 "ingredients": [{"name": "olive oil", "quantity": 1.5, "unit": "tbsp", "note": null}],
 "steps": [{"text": "Preheat your oven to 220°C.", "image": null}]}
```

## Actions

| Action | What it does |
|---|---|
| `meal_planner.add_recipe` | Add a recipe. Ingredients can be plain lines and are split into quantity/unit/name. `add_to_week: true` also adds it to this week. |
| `meal_planner.update_recipe` | Change some fields of a recipe. |
| `meal_planner.delete_recipe` | Delete a recipe. |
| `meal_planner.set_week_meals` | Replace this week's meals and mark the week planned (the card's Done button). |
| `meal_planner.add_week_meal` / `remove_week_meal` | Add or remove one meal this week. |
| `meal_planner.set_cooked` | Tick a meal as cooked (or untick). |
| `meal_planner.start_new_week` | Reset now. |
| `meal_planner.set_favourite` | Mark a recipe as a favourite (or not). |
| `meal_planner.set_recipe_image` | Use a photo from *My media* as a recipe's picture. |
| `meal_planner.import_from_url` | Import from a recipe link. |
| `meal_planner.import_from_photo` | Import from photos of a recipe card (`images` are media-source ids from *My media*). |

Websocket: `meal_planner/week`, `meal_planner/recipes`, `meal_planner/recipe {recipe_id}`.

## Tests

`tests/e2e.py` runs against a real Home Assistant (`tests/run.sh` starts one with `tests/configuration.yaml`;
`tests/client.py` onboards it). It covers set-up, manual add, link import (a local JSON-LD page), photo import
(a fake AI Task entity in `tests/fake_ai`), the weekly list, the timed reset and the bundled frontend files.
