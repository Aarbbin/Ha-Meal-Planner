"""Config flow for Meal Planner: one entry, with options for the weekly reset and AI."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_AI_TASK_ENTITY,
    CONF_RESET_DAY,
    CONF_RESET_TIME,
    DEFAULT_RESET_DAY,
    DEFAULT_RESET_TIME,
    DOMAIN,
    WEEKDAYS,
)


def _schema(options: dict[str, Any]) -> vol.Schema:
    ai = options.get(CONF_AI_TASK_ENTITY)
    return vol.Schema(
        {
            vol.Required(CONF_RESET_DAY, default=options.get(CONF_RESET_DAY, DEFAULT_RESET_DAY)): selector.SelectSelector(
                selector.SelectSelectorConfig(options=WEEKDAYS, translation_key="weekday")
            ),
            vol.Required(CONF_RESET_TIME, default=options.get(CONF_RESET_TIME, DEFAULT_RESET_TIME)): selector.TimeSelector(),
            vol.Optional(
                CONF_AI_TASK_ENTITY, description={"suggested_value": ai} if ai else None
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="ai_task")),
        }
    )


class MealPlannerConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="Meal Planner", data={}, options=user_input)
        return self.async_show_form(step_id="user", data_schema=_schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MealPlannerOptionsFlow()


class MealPlannerOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(step_id="init", data_schema=_schema(dict(self.config_entry.options)))
