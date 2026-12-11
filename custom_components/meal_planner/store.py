"""Storage and data model for Meal Planner.

Recipes and the meal plan live in Home Assistant's own storage
(.storage/meal_planner), so they are included in normal HA backups.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
import re
from typing import Any
import uuid

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    DEFAULT_MEAL_TYPE,
    MEAL_TYPES,
    RECIPE_FIELDS,
    SIGNAL_UPDATED,
    STATUS_PLANNED,
    STATUS_PLANNING,
    STORAGE_KEY,
    STORAGE_VERSION,
)

# "200 g rice", "1½ tbsp olive oil", "2 x 125g mozzarella", "1/2 cup milk"
_UNITS = (
    "grams?|kilograms?|millilit(?:re|er)s?|g|kg|mg|ml|l|litre|litres|liter|liters|tsp|tbsp|teaspoons?|tablespoons?|"
    "cups?|oz|lb|lbs|pinch|pinches|cloves?|tins?|cans?|packs?|packets?|"
    "pieces?|pcs|slices?|bunch(?:es)?|sachets?|pots?|unit\\(s\\)|units?"
)
_FRACTIONS = {"½": 0.5, "¼": 0.25, "¾": 0.75, "⅓": 1 / 3, "⅔": 2 / 3, "⅛": 0.125}
_ING_RE = re.compile(
    rf"^\s*(?P<qty>\d*\s?[½¼¾⅓⅔⅛]|(?:\d+\s+)?\d*[.,]?\d+(?:\s*/\s*\d+)?)?\s*"
    rf"(?:x\s*)?(?P<unit>(?:{_UNITS})\b\.?)?\s*(?:of\s+)?(?P<name>.+?)\s*$",
    re.IGNORECASE,
)


def _num(value: Any) -> float | int | None:
    """Turn '1 1/2', '½', '0,5', 2 into a number."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(value) if float(value).is_integer() else value
    text = str(value).strip().replace(",", ".")
    total = 0.0
    try:
        for part in text.split():
            if part[-1] in _FRACTIONS:
                total += float(part[:-1] or 0) + _FRACTIONS[part[-1]]
            elif "/" in part:
                num, den = part.split("/", 1)
                total += float(num) / float(den)
            else:
                total += float(part)
    except (ValueError, ZeroDivisionError, IndexError):
        return None
    total = round(total, 3)
    return int(total) if total.is_integer() else total


def _int(value: Any) -> int | None:
    num = _num(value)
    return None if num is None else int(round(num))


def parse_ingredient(text: str) -> dict[str, Any]:
    """Best-effort split of a free-text ingredient line."""
    text = " ".join(re.sub(r"\(s\)", "", str(text), flags=re.I).split())
    notes = re.findall(r"\(([^)]*)\)", text)
    note = ", ".join(n.strip() for n in notes if n.strip()) or None
    text = " ".join(re.sub(r"\([^)]*\)", " ", text).split())
    match = _ING_RE.match(text)
    if not match or not match.group("name"):
        return {"name": text, "quantity": None, "unit": None, "note": note}
    unit = match.group("unit")
    if unit and unit.lower().startswith("unit"):
        unit = None  # HelloFresh writes "2 unit(s) Chicken Breast"
    return {
        "name": match.group("name").strip(" ,"),
        "quantity": _num(re.sub(r"\s*/\s*", "/", match.group("qty") or "")),
        "unit": unit.rstrip(".").lower() if unit else None,
        "note": note,
    }


def normalize_ingredient(item: Any) -> dict[str, Any]:
    if isinstance(item, str):
        return parse_ingredient(item)
    item = dict(item)
    return {
        "name": str(item.get("name") or "").strip(),
        "quantity": _num(item.get("quantity")),
        "unit": (str(item["unit"]).strip() or None) if item.get("unit") else None,
        "note": (str(item["note"]).strip() or None) if item.get("note") else None,
    }


def normalize_step(item: Any) -> dict[str, Any]:
    if isinstance(item, str):
        return {"text": item.strip(), "image": None}
    item = dict(item)
    return {
        "text": str(item.get("text") or "").strip(),
        "image": item.get("image") or None,
    }


def normalize_recipe(data: dict[str, Any], existing: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a clean recipe dict in the shape the dashboard card reads."""
    recipe: dict[str, Any] = dict(existing or {})
    for key in RECIPE_FIELDS:
        if key in data:
            recipe[key] = data[key]

    recipe["name"] = str(recipe.get("name") or "Untitled recipe").strip()
    meal_type = str(recipe.get("meal_type") or DEFAULT_MEAL_TYPE).lower()
    recipe["meal_type"] = meal_type if meal_type in MEAL_TYPES else DEFAULT_MEAL_TYPE
    recipe["image"] = recipe.get("image") or None
    recipe["description"] = (recipe.get("description") or "").strip()
    recipe["prep_time"] = _int(recipe.get("prep_time"))
    recipe["total_time"] = _int(recipe.get("total_time"))
    recipe["servings"] = _int(recipe.get("servings"))
    tags = recipe.get("tags") or []
    if isinstance(tags, str):
        tags = [t for t in (s.strip() for s in tags.split(",")) if t]
    recipe["tags"] = [str(t) for t in tags]
    recipe["favourite"] = bool(recipe.get("favourite", False))
    recipe["source"] = recipe.get("source") or "manual"
    recipe["source_url"] = recipe.get("source_url") or None
    recipe["ingredients"] = [
        i for i in (normalize_ingredient(x) for x in recipe.get("ingredients") or []) if i["name"]
    ]
    steps = recipe.get("steps") or []
    if isinstance(steps, str):
        steps = [s for s in steps.split("\n") if s.strip()]
    recipe["steps"] = [s for s in (normalize_step(x) for x in steps) if s["text"]]
    return recipe


def last_reset_before(now: datetime, weekday: int, at: time) -> datetime:
    """The most recent reset moment at or before `now` (local time)."""
    candidate = datetime.combine(now.date(), at, tzinfo=now.tzinfo)
    candidate -= timedelta(days=(now.weekday() - weekday) % 7)
    if candidate > now:
        candidate -= timedelta(days=7)
    return candidate


class MealPlannerStore:
    """Holds recipes and this week's meal list, and saves them."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.recipes: dict[str, dict[str, Any]] = {}
        # week: {"start": iso, "status": planning|planned, "confirmed_at": iso|None,
        #        "meals": [{"recipe_id": "...", "cooked": False}]}
        self.week: dict[str, Any] = {}
        self.last_week: list[str] = []
        self.updated: str | None = None
        self.next_reset: datetime | None = None

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.recipes = data.get("recipes", {})
        self.week = data.get("week") or {}
        self.last_week = data.get("last_week", [])
        self.updated = data.get("updated")

    async def async_flush(self) -> None:
        """Write pending changes now (before a reload or shutdown)."""
        await self._store.async_save(self._data())

    @callback
    def _changed(self) -> None:
        self.updated = dt_util.utcnow().isoformat()
        self._store.async_delay_save(self._data, 1)
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)

    def _data(self) -> dict[str, Any]:
        return {
            "recipes": self.recipes,
            "week": self.week,
            "last_week": self.last_week,
            "updated": self.updated,
        }

    # Recipes

    @callback
    def add_recipe(self, data: dict[str, Any]) -> dict[str, Any]:
        recipe = normalize_recipe(data)
        recipe["id"] = uuid.uuid4().hex[:12]
        recipe["created"] = dt_util.utcnow().isoformat()
        self.recipes[recipe["id"]] = recipe
        self._changed()
        return recipe

    @callback
    def update_recipe(self, recipe_id: str, data: dict[str, Any]) -> dict[str, Any]:
        if recipe_id not in self.recipes:
            raise KeyError(recipe_id)
        recipe = normalize_recipe(data, self.recipes[recipe_id])
        self.recipes[recipe_id] = recipe
        self._changed()
        return recipe

    @callback
    def delete_recipe(self, recipe_id: str) -> None:
        if recipe_id not in self.recipes:
            raise KeyError(recipe_id)
        del self.recipes[recipe_id]
        self.week["meals"] = [m for m in self.week.get("meals", []) if m["recipe_id"] != recipe_id]
        self.last_week = [r for r in self.last_week if r != recipe_id]
        self._changed()

    # The week

    @callback
    def reset_week(self, start: datetime) -> None:
        """Start a new week: last week's picks are kept for reference, the list is emptied."""
        if self.week.get("meals"):
            self.last_week = [m["recipe_id"] for m in self.week["meals"]]
        self.week = {
            "start": start.isoformat(),
            "status": STATUS_PLANNING,
            "confirmed_at": None,
            "meals": [],
        }
        self._changed()

    def next_reset_due(self) -> datetime | None:
        value = self.week.get("next_reset")
        return dt_util.parse_datetime(value) if value else None

    @callback
    def set_next_reset(self, when: datetime) -> None:
        self.next_reset = when
        if self.week.get("next_reset") != when.isoformat():
            self.week["next_reset"] = when.isoformat()
            self._changed()
        else:
            async_dispatcher_send(self.hass, SIGNAL_UPDATED)

    def week_started(self) -> datetime | None:
        return dt_util.parse_datetime(self.week["start"]) if self.week.get("start") else None

    def _check(self, recipe_ids: list[str]) -> None:
        for recipe_id in recipe_ids:
            if recipe_id not in self.recipes:
                raise KeyError(recipe_id)

    @callback
    def set_week_meals(self, recipe_ids: list[str]) -> None:
        """The Done button: these are this week's meals."""
        self._check(recipe_ids)
        cooked = {m["recipe_id"] for m in self.week.get("meals", []) if m.get("cooked")}
        unique = list(dict.fromkeys(recipe_ids))
        self.week["meals"] = [{"recipe_id": r, "cooked": r in cooked} for r in unique]
        self.week["status"] = STATUS_PLANNED
        self.week["confirmed_at"] = dt_util.utcnow().isoformat()
        self._changed()

    @callback
    def add_week_meal(self, recipe_id: str) -> None:
        self._check([recipe_id])
        meals = self.week.setdefault("meals", [])
        if all(m["recipe_id"] != recipe_id for m in meals):
            meals.append({"recipe_id": recipe_id, "cooked": False})
        self._changed()

    @callback
    def remove_week_meal(self, recipe_id: str) -> None:
        self.week["meals"] = [m for m in self.week.get("meals", []) if m["recipe_id"] != recipe_id]
        self._changed()

    @callback
    def set_cooked(self, recipe_id: str, cooked: bool) -> None:
        for meal in self.week.get("meals", []):
            if meal["recipe_id"] == recipe_id:
                meal["cooked"] = cooked
                self._changed()
                return
        raise KeyError(recipe_id)

    def week_meals(self) -> list[dict[str, Any]]:
        """This week's meals as full recipes, in the order they were picked."""
        return [
            {**self.recipes[m["recipe_id"]], "cooked": bool(m.get("cooked"))}
            for m in self.week.get("meals", [])
            if m["recipe_id"] in self.recipes
        ]

    def recipe_summaries(self) -> list[dict[str, Any]]:
        return sorted(
            (
                {
                    "id": r["id"],
                    "name": r["name"],
                    "image": r.get("image"),
                    "description": r.get("description", ""),
                    "tags": r.get("tags", []),
                    "total_time": r.get("total_time"),
                    "meal_type": r.get("meal_type"),
                    "favourite": bool(r.get("favourite")),
                }
                for r in self.recipes.values()
            ),
            key=lambda r: r["name"].lower(),
        )
