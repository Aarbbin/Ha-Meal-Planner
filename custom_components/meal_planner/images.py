"""Recipe photos: saved under <config>/meal_planner_images and served at /meal_planner_images."""

from __future__ import annotations

from datetime import datetime
import logging
from pathlib import Path
from typing import Any

from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

_LOGGER = logging.getLogger(__name__)

IMAGE_URL = "/meal_planner_images"
IMAGE_FOLDER = "meal_planner_images"
MAX_SIZE = 1200


def image_dir(hass: HomeAssistant) -> Path:
    return Path(hass.config.path(IMAGE_FOLDER))


async def async_register_images(hass: HomeAssistant) -> None:
    folder = image_dir(hass)
    await hass.async_add_executor_job(lambda: folder.mkdir(exist_ok=True))
    await hass.http.async_register_static_paths(
        [StaticPathConfig(IMAGE_URL, str(folder), cache_headers=True)]
    )


def _valid_box(box: Any) -> tuple[float, float, float, float] | None:
    """A box is [left, top, right, bottom] as fractions (0-1) of the photo."""
    try:
        left, top, right, bottom = (float(v) for v in box)
    except (TypeError, ValueError):
        return None
    if max(left, top, right, bottom) > 1.5:  # given in percent
        left, top, right, bottom = (v / 100 for v in (left, top, right, bottom))
    left, top = max(0.0, left), max(0.0, top)
    right, bottom = min(1.0, right), min(1.0, bottom)
    # Ignore boxes that are tiny or the whole photo.
    if right - left < 0.15 or bottom - top < 0.15:
        return None
    return left, top, right, bottom


def save_recipe_image(hass: HomeAssistant, source: Path, recipe_id: str, box: Any = None) -> str:
    """Copy a photo (optionally cropped) into the image folder; return its URL. Runs in the executor."""
    from PIL import Image, ImageOps  # noqa: PLC0415

    folder = image_dir(hass)
    folder.mkdir(exist_ok=True)
    try:
        with Image.open(source) as img:
            img = ImageOps.exif_transpose(img)
            crop = _valid_box(box)
            if crop:
                w, h = img.size
                img = img.crop((int(crop[0] * w), int(crop[1] * h), int(crop[2] * w), int(crop[3] * h)))
            img.thumbnail((MAX_SIZE, MAX_SIZE))
            name = f"{recipe_id}-{datetime.now().strftime('%Y%m%d%H%M%S')}.jpg"
            img.convert("RGB").save(folder / name, "JPEG", quality=85)
    except OSError as err:
        raise HomeAssistantError(f"Could not read the photo: {err}") from err
    remove_recipe_images(hass, recipe_id, keep=name)
    return f"{IMAGE_URL}/{name}"


def remove_recipe_images(hass: HomeAssistant, recipe_id: str, keep: str | None = None) -> None:
    """Delete saved photos of a recipe. Runs in the executor."""
    folder = image_dir(hass)
    if not folder.exists():
        return
    for file in folder.glob(f"{recipe_id}-*.jpg"):
        if file.name != keep:
            file.unlink(missing_ok=True)


async def async_media_path(hass: HomeAssistant, media_content_id: str) -> Path:
    from homeassistant.components import media_source  # noqa: PLC0415

    media = await media_source.async_resolve_media(hass, media_content_id, None)
    if media.path is None:
        raise HomeAssistantError("Only photos stored in Home Assistant's media folders can be used")
    return Path(media.path)
