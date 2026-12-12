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


def _saturation_map(img: Any, width: int = 160) -> tuple[list[list[bool]], int, int]:
    """Downscaled grid of 'colourful' pixels (food photos are colourful, printed text and paper aren't)."""
    small = img.convert("RGB")
    small.thumbnail((width, width))
    w, h = small.size
    hsv = small.convert("HSV")
    sat = list(hsv.getchannel("S").getdata())
    val = list(hsv.getchannel("V").getdata())
    grid = [[sat[y * w + x] > 70 and val[y * w + x] > 40 for x in range(w)] for y in range(h)]
    return grid, w, h


def colourfulness(img: Any) -> float:
    grid, w, h = _saturation_map(img)
    return sum(map(sum, grid)) / float(w * h)


def _longest_run(flags: list[bool]) -> tuple[int, int]:
    best, start = (0, 0), None
    for i, flag in enumerate([*flags, False]):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            if i - start > best[1] - best[0]:
                best = (start, i)
            start = None
    return best


def find_photo_box(img: Any) -> tuple[float, float, float, float] | None:
    """Best guess at the food photo on a card: the largest band of colourful rows and columns."""
    grid, w, h = _saturation_map(img)
    rows = [sum(r) / w > 0.35 for r in grid]
    top, bottom = _longest_run(rows)
    if bottom - top < h * 0.15:
        return None
    cols = [sum(grid[y][x] for y in range(top, bottom)) / (bottom - top) > 0.35 for x in range(w)]
    left, right = _longest_run(cols)
    if right - left < w * 0.15:
        return None
    return left / w, top / h, right / w, bottom / h


def _box_colourfulness(img: Any, box: tuple[float, float, float, float]) -> float:
    w, h = img.size
    return colourfulness(img.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h))))


def pick_dish_photo(sources: list[Path], ai_index: Any, ai_box: Any) -> tuple[int, Any]:
    """Choose which photo shows the dish and where, checking the AI's answer against the pixels.

    Runs in the executor. The AI sometimes picks the steps side of a card, or a box
    around text; the side with the food photo is far more colourful than the printed steps.
    """
    from PIL import Image, ImageOps  # noqa: PLC0415

    images = []
    for src in sources:
        with Image.open(src) as img:
            images.append(ImageOps.exif_transpose(img).copy())
    # Score each photo by the size of its biggest colourful block: the front of a card has one
    # large food photo; the back has small step photos between lines of text.
    found = [find_photo_box(img) for img in images]
    area = [(b[2] - b[0]) * (b[3] - b[1]) if b else 0.0 for b in found]
    best = max(range(len(images)), key=lambda i: area[i])
    index = ai_index if isinstance(ai_index, int) and 0 <= ai_index < len(images) else best
    if area[index] < 0.6 * area[best]:
        _LOGGER.debug("AI chose photo %s (photo area %.2f); using photo %s (%.2f)", index, area[index], best, area[best])
        index, ai_box = best, None
    img = images[index]
    box = _valid_box(ai_box)
    if box and _box_colourfulness(img, box) < 0.5:
        _LOGGER.debug("AI's photo box %s isn't the food photo; using the colourful block instead", box)
        box = None
    if box is None:
        box = found[index]
    return index, box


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
