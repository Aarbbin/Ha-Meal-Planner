"""The "Meals" sidebar page for managing recipes."""

from __future__ import annotations

from pathlib import Path

import logging

from homeassistant.components import panel_custom
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.lovelace.resources import ResourceStorageCollection
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

PANEL_URL = f"/{DOMAIN}_static"
PANEL_FILE = "meal-planner-panel.js"
CARD_FILE = "meal-plan-card.js"
FRONTEND_VERSIONS = f"{DOMAIN}_frontend_versions"


async def async_register_panel(hass: HomeAssistant) -> None:
    folder = Path(__file__).parent / "frontend"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(PANEL_URL, str(folder), cache_headers=False)]
    )
    version = (await hass.async_add_executor_job((folder / PANEL_FILE).stat)).st_mtime_ns
    # The page and card compare these with the copy they were loaded from, and
    # reload themselves after an update (see meal_planner/frontend).
    versions = hass.data.setdefault(FRONTEND_VERSIONS, {})
    versions["panel"] = str(version)
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path="meal-planner",
        webcomponent_name="meal-planner-panel",
        sidebar_title="Meals",
        sidebar_icon="mdi:chef-hat",
        module_url=f"{PANEL_URL}/{PANEL_FILE}?v={version}",
        require_admin=False,
    )

    # The dashboard card ships inside the integration, so one update covers both.
    # It is added as a dashboard resource: those load after the frontend has started.
    # (add_extra_js_url loads too early: the frontend then swaps in its own custom
    # element registry and the card's definition is lost.)
    card = folder / CARD_FILE
    if await hass.async_add_executor_job(card.exists):
        card_version = (await hass.async_add_executor_job(card.stat)).st_mtime_ns
        versions["card"] = str(card_version)
        await _async_register_card(hass, f"{PANEL_URL}/{CARD_FILE}", f"{PANEL_URL}/{CARD_FILE}?v={card_version}")


async def _async_register_card(hass: HomeAssistant, base: str, url: str) -> None:
    data = hass.data.get(LOVELACE_DATA)
    resources = getattr(data, "resources", None)
    if not isinstance(resources, ResourceStorageCollection):
        _LOGGER.warning(
            "Dashboard resources are managed in YAML, so the Meal Plan Card can't be added "
            "automatically. Add this resource yourself: url: %s, type: module",
            base,
        )
        return
    await resources.async_get_info()  # loads the collection if it isn't yet
    mine = [item for item in resources.async_items() if str(item.get("url", "")).startswith(base)]
    if not mine:
        await resources.async_create_item({"res_type": "module", "url": url})
        return
    if mine[0]["url"] != url:
        await resources.async_update_item(mine[0]["id"], {"res_type": "module", "url": url})
    for extra in mine[1:]:
        await resources.async_delete_item(extra["id"])
