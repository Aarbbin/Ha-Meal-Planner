"""Meal Planner: recipes and a weekly meal plan for Home Assistant."""

from __future__ import annotations

from datetime import datetime, time, timedelta
import logging
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AI_TASK_ENTITY,
    CONF_RESET_DAY,
    CONF_RESET_TIME,
    DEFAULT_RESET_DAY,
    DEFAULT_RESET_TIME,
    DOMAIN,
    EVENT_WEEK_RESET,
    MEAL_TYPES,
    STATUS_PLANNING,
    WEEKDAYS,
)
from .images import (
    async_media_path,
    async_register_images,
    pick_dish_photo,
    remove_recipe_images,
    save_recipe_image,
)
from .importers import async_import_photo, async_import_url
from .panel import FRONTEND_VERSIONS, async_register_panel
from .store import MealPlannerStore, last_reset_before

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_INGREDIENT = vol.Any(
    cv.string,
    vol.Schema(
        {
            vol.Required("name"): cv.string,
            vol.Optional("quantity"): vol.Any(None, vol.Coerce(float), cv.string),
            vol.Optional("unit"): vol.Any(None, cv.string),
            vol.Optional("note"): vol.Any(None, cv.string),
        }
    ),
)
_STEP = vol.Any(
    cv.string,
    vol.Schema({vol.Required("text"): cv.string, vol.Optional("image"): vol.Any(None, cv.string)}),
)
_RECIPE_FIELDS = {
    vol.Optional("meal_type"): vol.In(MEAL_TYPES),
    vol.Optional("image"): vol.Any(None, cv.string),
    vol.Optional("description"): vol.Any(None, cv.string),
    vol.Optional("prep_time"): vol.Any(None, vol.Coerce(int)),
    vol.Optional("total_time"): vol.Any(None, vol.Coerce(int)),
    vol.Optional("servings"): vol.Any(None, vol.Coerce(int)),
    vol.Optional("tags"): vol.Any(cv.string, [cv.string]),
    vol.Optional("source"): cv.string,
    vol.Optional("source_url"): vol.Any(None, cv.string),
    vol.Optional("ingredients"): vol.Any(cv.string, [_INGREDIENT]),
    vol.Optional("steps"): vol.Any(cv.string, [_STEP]),
    vol.Optional("favourite"): cv.boolean,
}
ADD_RECIPE_SCHEMA = vol.Schema(
    {vol.Required("name"): cv.string, **_RECIPE_FIELDS, vol.Optional("add_to_week", default=False): cv.boolean}
)
UPDATE_RECIPE_SCHEMA = vol.Schema(
    {vol.Required("recipe_id"): cv.string, vol.Optional("name"): cv.string, **_RECIPE_FIELDS}
)
RECIPE_ID_SCHEMA = vol.Schema({vol.Required("recipe_id"): cv.string})
SET_WEEK_SCHEMA = vol.Schema({vol.Required("recipe_ids"): vol.All(cv.ensure_list, [cv.string])})
SET_COOKED_SCHEMA = vol.Schema(
    {vol.Required("recipe_id"): cv.string, vol.Optional("cooked", default=True): cv.boolean}
)
EMPTY_SCHEMA = vol.Schema({})
SET_FAVOURITE_SCHEMA = vol.Schema(
    {vol.Required("recipe_id"): cv.string, vol.Optional("favourite", default=True): cv.boolean}
)
IMPORT_URL_SCHEMA = vol.Schema(
    {vol.Required("url"): cv.url, vol.Optional("add_to_week", default=False): cv.boolean}
)
_MEDIA = vol.Schema(
    {vol.Required("media_content_id"): cv.string, vol.Optional("media_content_type"): cv.string},
    extra=vol.ALLOW_EXTRA,
)
SET_IMAGE_SCHEMA = vol.Schema(
    {
        vol.Required("recipe_id"): cv.string,
        vol.Required("image"): _MEDIA,
    }
)
IMPORT_PHOTO_SCHEMA = vol.Schema(
    {
        vol.Required("images"): vol.All(cv.ensure_list, [_MEDIA]),
        vol.Optional("ai_task_entity"): cv.entity_id,
        vol.Optional("servings"): vol.Coerce(int),
        vol.Optional("add_to_week", default=False): cv.boolean,
    }
)


def _store(hass: HomeAssistant) -> MealPlannerStore:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError("Meal Planner is not set up")
    return entries[0].runtime_data


def _reset_schedule(entry: ConfigEntry) -> tuple[int, time]:
    day = entry.options.get(CONF_RESET_DAY, DEFAULT_RESET_DAY)
    at = dt_util.parse_time(entry.options.get(CONF_RESET_TIME, DEFAULT_RESET_TIME)) or time(17)
    return WEEKDAYS.index(day), at


def week_info(store: MealPlannerStore) -> dict[str, Any]:
    """What the card needs about this week."""
    return {
        "status": store.week.get("status", STATUS_PLANNING),
        "week_start": store.week.get("start"),
        "next_reset": store.next_reset.isoformat() if store.next_reset else None,
        "confirmed_at": store.week.get("confirmed_at"),
        "updated": store.updated,
        "meals": store.week_meals(),
    }


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register services and websocket commands once."""

    def _missing(err: KeyError):
        return ServiceValidationError(f"No recipe with id {err.args[0]}")

    def _maybe_add(store: MealPlannerStore, recipe: dict[str, Any], add: bool) -> None:
        if add:
            store.add_week_meal(recipe["id"])

    async def add_recipe(call: ServiceCall) -> ServiceResponse:
        store = _store(hass)
        data = dict(call.data)
        add = data.pop("add_to_week", False)
        recipe = store.add_recipe(data)
        _maybe_add(store, recipe, add)
        return {"recipe": recipe}

    async def update_recipe(call: ServiceCall) -> ServiceResponse:
        data = dict(call.data)
        recipe_id = data.pop("recipe_id")
        try:
            return {"recipe": _store(hass).update_recipe(recipe_id, data)}
        except KeyError as err:
            raise _missing(err) from err

    async def delete_recipe(call: ServiceCall) -> None:
        try:
            _store(hass).delete_recipe(call.data["recipe_id"])
        except KeyError as err:
            raise _missing(err) from err
        await hass.async_add_executor_job(remove_recipe_images, hass, call.data["recipe_id"])

    async def set_favourite(call: ServiceCall) -> ServiceResponse:
        try:
            return {"recipe": _store(hass).update_recipe(call.data["recipe_id"], {"favourite": call.data["favourite"]})}
        except KeyError as err:
            raise _missing(err) from err

    async def set_recipe_image(call: ServiceCall) -> ServiceResponse:
        store = _store(hass)
        recipe_id = call.data["recipe_id"]
        if recipe_id not in store.recipes:
            raise ServiceValidationError(f"No recipe with id {recipe_id}")
        path = await async_media_path(hass, call.data["image"]["media_content_id"])
        url = await hass.async_add_executor_job(save_recipe_image, hass, path, recipe_id)
        return {"recipe": store.update_recipe(recipe_id, {"image": url})}

    async def set_week_meals(call: ServiceCall) -> None:
        try:
            _store(hass).set_week_meals(call.data["recipe_ids"])
        except KeyError as err:
            raise _missing(err) from err

    async def add_week_meal(call: ServiceCall) -> None:
        try:
            _store(hass).add_week_meal(call.data["recipe_id"])
        except KeyError as err:
            raise _missing(err) from err

    async def remove_week_meal(call: ServiceCall) -> None:
        _store(hass).remove_week_meal(call.data["recipe_id"])

    async def set_cooked(call: ServiceCall) -> None:
        try:
            _store(hass).set_cooked(call.data["recipe_id"], call.data["cooked"])
        except KeyError as err:
            raise ServiceValidationError(f"{err.args[0]} is not in this week's meals") from err

    async def start_new_week(call: ServiceCall) -> None:
        _start_week(hass, _store(hass), dt_util.now())

    async def import_from_url(call: ServiceCall) -> ServiceResponse:
        store = _store(hass)
        parsed = await async_import_url(hass, call.data["url"])
        # Importing the same link again refreshes that recipe instead of duplicating it.
        existing = next(
            (r for r in store.recipes.values() if r.get("source_url") and r["source_url"] == parsed["source_url"]),
            None,
        )
        recipe = store.update_recipe(existing["id"], parsed) if existing else store.add_recipe(parsed)
        _maybe_add(store, recipe, call.data["add_to_week"])
        return {"recipe": recipe}

    async def import_from_photo(call: ServiceCall) -> ServiceResponse:
        store = _store(hass)
        entry = hass.config_entries.async_entries(DOMAIN)[0]
        entity = call.data.get("ai_task_entity") or entry.options.get(CONF_AI_TASK_ENTITY) or None
        paths = [await async_media_path(hass, img["media_content_id"]) for img in call.data["images"]]
        parsed = await async_import_photo(hass, call.data["images"], entity, call.data.get("servings"))
        box = parsed.pop("photo_box", None)
        index = parsed.pop("photo_image", None)
        try:
            index, box = await hass.async_add_executor_job(pick_dish_photo, paths, index, box)
        except OSError as err:
            _LOGGER.warning("Could not check the card photos: %s", err)
            if not isinstance(index, int) or not 0 <= index < len(paths):
                index, box = 0, None
        recipe = store.add_recipe(parsed)
        # Use the dish photo from the card (the whole first photo if the AI didn't find one).
        try:
            url = await hass.async_add_executor_job(save_recipe_image, hass, paths[index], recipe["id"], box)
            recipe = store.update_recipe(recipe["id"], {"image": url})
        except HomeAssistantError as err:
            _LOGGER.warning("Saved the recipe but not its photo: %s", err)
        _maybe_add(store, recipe, call.data["add_to_week"])
        return {"recipe": recipe}

    services = [
        ("add_recipe", add_recipe, ADD_RECIPE_SCHEMA, SupportsResponse.OPTIONAL),
        ("update_recipe", update_recipe, UPDATE_RECIPE_SCHEMA, SupportsResponse.OPTIONAL),
        ("delete_recipe", delete_recipe, RECIPE_ID_SCHEMA, SupportsResponse.NONE),
        ("set_week_meals", set_week_meals, SET_WEEK_SCHEMA, SupportsResponse.NONE),
        ("add_week_meal", add_week_meal, RECIPE_ID_SCHEMA, SupportsResponse.NONE),
        ("remove_week_meal", remove_week_meal, RECIPE_ID_SCHEMA, SupportsResponse.NONE),
        ("set_cooked", set_cooked, SET_COOKED_SCHEMA, SupportsResponse.NONE),
        ("start_new_week", start_new_week, EMPTY_SCHEMA, SupportsResponse.NONE),
        ("set_favourite", set_favourite, SET_FAVOURITE_SCHEMA, SupportsResponse.OPTIONAL),
        ("set_recipe_image", set_recipe_image, SET_IMAGE_SCHEMA, SupportsResponse.OPTIONAL),
        ("import_from_url", import_from_url, IMPORT_URL_SCHEMA, SupportsResponse.OPTIONAL),
        ("import_from_photo", import_from_photo, IMPORT_PHOTO_SCHEMA, SupportsResponse.OPTIONAL),
    ]
    for name, handler, schema, response in services:
        hass.services.async_register(DOMAIN, name, handler, schema=schema, supports_response=response)

    websocket_api.async_register_command(hass, ws_week)
    websocket_api.async_register_command(hass, ws_recipes)
    websocket_api.async_register_command(hass, ws_recipe)
    websocket_api.async_register_command(hass, ws_frontend)
    await async_register_images(hass)
    await async_register_panel(hass)
    return True


@callback
def _start_week(hass: HomeAssistant, store: MealPlannerStore, start: datetime) -> None:
    store.reset_week(start)
    hass.bus.async_fire(EVENT_WEEK_RESET, {"week_start": start.isoformat(), "last_week": store.last_week})


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    store = MealPlannerStore(hass)
    await store.async_load()
    entry.runtime_data = store
    weekday, at = _reset_schedule(entry)

    @callback
    def _schedule(_fired: datetime | None = None) -> None:
        now = dt_util.now()
        last = last_reset_before(now, weekday, at)
        due = store.next_reset_due()
        if store.week_started() is None:
            store.reset_week(last)  # first run: start in planning mode, no event
        elif due is not None and now >= due:
            # The reset time has come, or passed while Home Assistant was off.
            _start_week(hass, store, last)
        # Changing the reset day/time only moves the next reset; it never wipes the week.
        store.set_next_reset(last + timedelta(days=7))
        entry.async_on_unload(async_track_point_in_time(hass, _schedule, store.next_reset))

    _schedule()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    await entry.runtime_data.async_flush()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


@websocket_api.websocket_command({vol.Required("type"): "meal_planner/week"})
@callback
def ws_week(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """This week's status and meals."""
    try:
        store = _store(hass)
    except ServiceValidationError as err:
        connection.send_error(msg["id"], "not_loaded", str(err))
        return
    connection.send_result(msg["id"], week_info(store))


@websocket_api.websocket_command({vol.Required("type"): "meal_planner/frontend"})
@callback
def ws_frontend(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Versions of the page and card files being served, so old copies can reload."""
    connection.send_result(msg["id"], dict(hass.data.get(FRONTEND_VERSIONS, {})))


@websocket_api.websocket_command({vol.Required("type"): "meal_planner/recipes"})
@callback
def ws_recipes(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Return every recipe in full."""
    try:
        store = _store(hass)
    except ServiceValidationError as err:
        connection.send_error(msg["id"], "not_loaded", str(err))
        return
    connection.send_result(msg["id"], {"recipes": sorted(store.recipes.values(), key=lambda r: r["name"].lower())})


@websocket_api.websocket_command({vol.Required("type"): "meal_planner/recipe", vol.Required("recipe_id"): str})
@callback
def ws_recipe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Return one recipe in full."""
    try:
        recipe = _store(hass).recipes.get(msg["recipe_id"])
    except ServiceValidationError as err:
        connection.send_error(msg["id"], "not_loaded", str(err))
        return
    if recipe is None:
        connection.send_error(msg["id"], "not_found", "No such recipe")
        return
    connection.send_result(msg["id"], {"recipe": recipe})
