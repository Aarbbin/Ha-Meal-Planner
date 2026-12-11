"""The "Meals" sidebar page for managing recipes."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

from .const import DOMAIN

PANEL_URL = f"/{DOMAIN}_static"
PANEL_FILE = "meal-planner-panel.js"
CARD_FILE = "meal-plan-card.js"


async def async_register_panel(hass: HomeAssistant) -> None:
    folder = Path(__file__).parent / "frontend"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(PANEL_URL, str(folder), cache_headers=False)]
    )
    version = (await hass.async_add_executor_job((folder / PANEL_FILE).stat)).st_mtime_ns
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path="meal-planner",
        webcomponent_name="meal-planner-panel",
        sidebar_title="Meals",
        sidebar_icon="mdi:chef-hat",
        module_url=f"{PANEL_URL}/{PANEL_FILE}?v={version}",
        require_admin=False,
    )

    # The dashboard card ships inside the integration, so one update covers both
    # and nobody has to add a Lovelace resource by hand.
    card = folder / CARD_FILE
    if await hass.async_add_executor_job(card.exists):
        card_version = (await hass.async_add_executor_job(card.stat)).st_mtime_ns
        frontend.add_extra_js_url(hass, f"{PANEL_URL}/{CARD_FILE}?v={card_version}")
