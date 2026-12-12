"""Recipe importers: a recipe web page (schema.org JSON-LD) and a photo (via AI Task)."""

from __future__ import annotations

from html import unescape
from html.parser import HTMLParser
import json
import logging
import re
from typing import Any
from urllib.parse import urlparse

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

_LOGGER = logging.getLogger(__name__)

_ISO_DURATION = re.compile(
    r"^P(?:(?P<d>\d+)D)?(?:T(?:(?P<h>\d+)H)?(?:(?P<m>\d+)M)?(?:(?P<s>\d+)S)?)?$", re.I
)
_TAG_RE = re.compile(r"<[^>]+>")


def _minutes(value: Any) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    match = _ISO_DURATION.match(str(value).strip())
    if not match:
        return None
    parts = {k: int(v or 0) for k, v in match.groupdict().items()}
    return parts["d"] * 1440 + parts["h"] * 60 + parts["m"] + (1 if parts["s"] >= 30 else 0)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        value = " ".join(_text(v) for v in value)
    return " ".join(unescape(_TAG_RE.sub(" ", str(value))).split())


def _image(value: Any) -> str | None:
    if not value:
        return None
    if isinstance(value, list):
        return _image(value[0])
    if isinstance(value, dict):
        return value.get("url") or value.get("contentUrl")
    return str(value)


class _JsonLdCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.blocks: list[str] = []
        self._in = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "script" and (dict(attrs).get("type") or "").lower() == "application/ld+json":
            self._in = True
            self.blocks.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._in = False

    def handle_data(self, data: str) -> None:
        if self._in:
            self.blocks[-1] += data


def _walk(node: Any):
    if isinstance(node, list):
        for item in node:
            yield from _walk(item)
    elif isinstance(node, dict):
        yield node
        if "@graph" in node:
            yield from _walk(node["@graph"])


def _is_recipe(node: dict[str, Any]) -> bool:
    kind = node.get("@type")
    kinds = kind if isinstance(kind, list) else [kind]
    return "Recipe" in kinds


def _steps(value: Any) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for item in value if isinstance(value, list) else [value]:
        if not item:
            continue
        if isinstance(item, str):
            steps.extend({"text": t, "image": None} for t in (_text(x) for x in item.split("\n")) if t)
        elif isinstance(item, dict) and item.get("itemListElement"):  # HowToSection
            steps.extend(_steps(item["itemListElement"]))
        elif isinstance(item, dict):
            text = _text(item.get("text") or item.get("name"))
            if text:
                steps.append({"text": text, "image": _image(item.get("image"))})
    return steps


def recipe_from_jsonld(node: dict[str, Any], url: str) -> dict[str, Any]:
    host = urlparse(url).hostname or ""
    hellofresh = "hellofresh." in host
    prep = _minutes(node.get("prepTime"))
    cook = _minutes(node.get("cookTime"))
    total = _minutes(node.get("totalTime"))
    if hellofresh and node.get("totalTime"):
        # HelloFresh's totalTime holds the cook time only (as handled by recipe-scrapers).
        total = (prep or 0) + (total or 0) or None
    elif total is None and (prep or cook):
        total = (prep or 0) + (cook or 0)

    servings = node.get("recipeYield")
    if isinstance(servings, list):
        servings = servings[0] if servings else None
    if isinstance(servings, str):
        found = re.search(r"\d+", servings)
        servings = int(found.group()) if found else None

    tags: list[str] = []
    for key in ("recipeCategory", "recipeCuisine", "keywords"):
        value = node.get(key)
        if isinstance(value, str):
            value = value.split(",")
        for tag in value or []:
            tag = _text(tag)
            if tag and tag.lower() not in (t.lower() for t in tags):
                tags.append(tag)

    return {
        "name": _text(node.get("name")),
        "description": _text(node.get("description")),
        "image": _image(node.get("image")),
        "prep_time": prep,
        "total_time": total,
        "servings": servings,
        "tags": tags[:10],
        "source": "hellofresh" if hellofresh else "web",
        "source_url": url,
        "ingredients": [_text(i) for i in node.get("recipeIngredient") or [] if _text(i)],
        "steps": _steps(node.get("recipeInstructions")),
    }


def parse_recipe_html(html: str, url: str) -> dict[str, Any]:
    collector = _JsonLdCollector()
    collector.feed(html)
    for block in collector.blocks:
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        for node in _walk(data):
            if _is_recipe(node):
                return recipe_from_jsonld(node, url)
    raise HomeAssistantError(
        "No recipe data found on that page. It needs schema.org Recipe markup, "
        "which HelloFresh recipe pages and most recipe sites have."
    )


async def async_import_url(hass: HomeAssistant, url: str) -> dict[str, Any]:
    session = async_get_clientsession(hass)
    try:
        async with session.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Home Assistant Meal Planner)", "Accept-Language": "en"},
            timeout=30,
        ) as resp:
            resp.raise_for_status()
            html = await resp.text()
            final_url = str(resp.url)
    except Exception as err:  # noqa: BLE001
        raise HomeAssistantError(f"Could not fetch {url}: {err}") from err
    return parse_recipe_html(html, final_url)


PHOTO_INSTRUCTIONS = """You are reading photos of a printed recipe card (for example a HelloFresh card; \
one side usually has the title, a photo of the dish, times and ingredients, the other has numbered steps).
Extract the recipe and reply with ONLY a JSON object, no other text, in this exact shape:
{"name": str, "description": str, "prep_time": int|null, "total_time": int|null, \
"servings": int|null, "tags": [str], \
"ingredients": [{"name": str, "quantity": number|null, "unit": str|null, "note": str|null}], \
"steps": [str], "photo_image": int|null, "photo_box": [left, top, right, bottom] | null}
The photos may be in any order: one side of a card usually shows the finished dish, the other the steps.
"photo_image" is which photo (0 = the first) shows the finished dish. "photo_box" is where that dish photo \
is in that image, as fractions from 0 to 1 of the image's width and height (left, top, right, bottom). \
Fit it tightly around the food photo only, leaving out the title, text and card edges. \
Use null for both if no photo shows the dish.
Times are in minutes. Use the quantities for %s servings if the card lists several serving sizes. \
Keep each numbered step as one string, in order, without the number. \
Do not invent anything that is not on the card; use null or [] when it is missing."""


def _extract_json(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    text = str(value)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise HomeAssistantError(f"The AI did not return a recipe. It said: {text[:200]}")
    try:
        return json.loads(text[start : end + 1])
    except ValueError as err:
        raise HomeAssistantError(f"Could not read the AI's answer as a recipe: {err}") from err


async def async_import_photo(
    hass: HomeAssistant,
    images: list[dict[str, Any]],
    ai_task_entity: str | None,
    servings: int | None,
) -> dict[str, Any]:
    if "ai_task" not in hass.config.components:
        raise HomeAssistantError(
            "Photo import needs an AI Task entity (for example OpenAI, Google Gemini, "
            "Anthropic or Ollama with a vision model). Set one up first."
        )
    from homeassistant.components.ai_task import async_generate_data  # noqa: PLC0415

    attachments = [
        {
            "media_content_id": img["media_content_id"],
            "media_content_type": img.get("media_content_type", "image/jpeg"),
        }
        for img in images
    ]
    result = await async_generate_data(
        hass,
        task_name="meal planner recipe card import",
        entity_id=ai_task_entity,
        instructions=PHOTO_INSTRUCTIONS % (servings or "the default number of"),
        attachments=attachments,
    )
    recipe = _extract_json(result.data)
    if not recipe.get("name"):
        raise HomeAssistantError("The AI could not find a recipe in that photo.")
    recipe["source"] = "hellofresh"
    recipe.pop("image", None)
    return recipe  # includes "photo_box", used by the caller to crop the recipe photo
