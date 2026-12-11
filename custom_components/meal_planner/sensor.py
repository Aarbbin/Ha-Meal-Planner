"""Sensors the dashboard card reads."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import week_info
from .const import SIGNAL_UPDATED
from .store import MealPlannerStore


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    store: MealPlannerStore = entry.runtime_data
    async_add_entities([MealPlanSensor(store, entry), RecipesSensor(store, entry)])


class _Base(SensorEntity):
    _attr_should_poll = False
    _attr_has_entity_name = False

    def __init__(self, store: MealPlannerStore, entry: ConfigEntry) -> None:
        self.store = store
        self._attr_unique_id = f"{entry.entry_id}_{self._key}"
        self.entity_id = self._entity_id

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_UPDATED, self.async_write_ha_state)
        )


class MealPlanSensor(_Base):
    """sensor.meal_plan: this week's chosen meals with full recipes inline."""

    _key = "meal_plan"
    _entity_id = "sensor.meal_plan"
    _attr_name = "Meal plan"
    _attr_icon = "mdi:silverware-fork-knife"
    _attr_native_unit_of_measurement = "meals"
    # Full recipes are large; keep them out of the recorder database.
    _unrecorded_attributes = frozenset({"meals"})

    @property
    def native_value(self) -> int:
        return len(self.store.week.get("meals", []))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return week_info(self.store)


class RecipesSensor(_Base):
    """sensor.meal_planner_recipes: the recipe library, as summaries."""

    _key = "recipes"
    _entity_id = "sensor.meal_planner_recipes"
    _attr_name = "Meal planner recipes"
    _attr_icon = "mdi:book-open-variant"
    _attr_native_unit_of_measurement = "recipes"
    _unrecorded_attributes = frozenset({"recipes"})

    @property
    def native_value(self) -> int:
        return len(self.store.recipes)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"recipes": self.store.recipe_summaries(), "last_week": self.store.last_week}
