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


GOUSTO_API = "https://production-api.gousto.co.uk/cmsreadbroker/v1/recipe/{slug}"
_P_SPLIT = re.compile(r"</p>|<br\s*/?>|</li>", re.I)


def _html_sentences(html: str) -> str:
    """'<p>Boil a kettle</p><p>Add the rice</p>' -> 'Boil a kettle. Add the rice.'"""
    parts = [_text(p) for p in _P_SPLIT.split(html or "")]
    parts = [p if p[-1:] in ".!?:" else p + "." for p in parts if p]
    return " ".join(parts)


def _gousto_image(media: Any) -> str | None:
    """Gousto gives several sizes: [{'image': url, 'width': 400}, ...]; take a mid-size one."""
    images = (media or {}).get("images") if isinstance(media, dict) else None
    if not images:
        return None
    images = sorted((i for i in images if isinstance(i, dict) and (i.get("image") or i.get("url"))), key=lambda i: i.get("width") or 0)
    if not images:
        return None
    pick = next((i for i in images if (i.get("width") or 0) >= 700), images[-1])
    return pick.get("image") or pick.get("url")


_GOUSTO_COUNT = re.compile(r"\s+x\s*(\d+)\b", re.I)
_GOUSTO_AMOUNT = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([a-z]+)?\s*$", re.I)


def _gousto_ingredient(label: str) -> dict[str, Any] | str | None:
    """'White basmati rice (130g)', 'Garlic clove x2', 'Ground cumin x0 (1tsp)' -> ingredient.

    Gousto lists a second copy of some ingredients marked 'x0' (an amount for another box
    size that isn't in the 2-person box), so those are skipped.
    """
    count = _GOUSTO_COUNT.search(label)
    if count and int(count.group(1)) == 0:
        return None
    amount = re.search(r"\(([^)]*)\)\s*$", label)
    name = _GOUSTO_COUNT.sub(" ", label[: amount.start()] if amount else label)
    name = " ".join(name.split()).strip(" ,")
    if not count and not amount:
        return label  # older free-text style, e.g. "50g solid creamed coconut"
    quantity = unit = note = None
    parsed = _GOUSTO_AMOUNT.match(amount.group(1)) if amount else None
    if count:
        quantity = int(count.group(1))
        note = amount.group(1).strip() if amount else None
    elif parsed:
        quantity, unit = float(parsed.group(1)), (parsed.group(2) or "").lower() or None
        quantity = int(quantity) if quantity.is_integer() else quantity
    elif amount:
        note = amount.group(1).strip() or None
    return {"name": name, "quantity": quantity, "unit": unit, "note": note}


def _gousto_ingredients(items: Any) -> list[Any]:
    result: list[Any] = []
    seen: set[str] = set()
    for item in items or []:
        label = _text(item.get("label")) if isinstance(item, dict) else ""
        ingredient = _gousto_ingredient(label) if label else None
        if not ingredient:
            continue
        key = (ingredient["name"] if isinstance(ingredient, dict) else ingredient).lower()
        if key in seen:
            continue  # same ingredient listed again for another box size
        seen.add(key)
        result.append(ingredient)
    return result


def recipe_from_gousto(entry: dict[str, Any], url: str) -> dict[str, Any]:
    """Map Gousto's recipe API ('data' -> 'entry') to our recipe shape."""
    prep_times = entry.get("prep_times") or {}
    servings = total = None
    if isinstance(prep_times, dict) and prep_times:
        # {"for_2": 25, "for_4": 30}: use the 2-person box, which the ingredient amounts are for.
        def people(key: str) -> int:
            found = re.search(r"\d+", key)
            return int(found.group()) if found else 0

        key = min(prep_times, key=people)
        servings, total = people(key) or None, _minutes(prep_times[key]) if isinstance(prep_times[key], str) else prep_times[key]
    image = (entry.get("seo") or {}).get("open_graph_image") or _gousto_image(entry.get("media"))
    tags = []
    for cat in entry.get("categories") or []:
        title = cat.get("title") if isinstance(cat, dict) else cat
        if title and len(tags) < 6:
            tags.append(_text(title))
    steps = []
    for step in sorted(
        (s for s in entry.get("cooking_instructions") or [] if isinstance(s, dict)),
        key=lambda s: s.get("order") or 0,
    ):
        text = _html_sentences(step.get("instruction") or "")
        if text:
            steps.append({"text": text, "image": _gousto_image(step.get("media"))})
    return {
        "name": _text(entry.get("title")),
        "description": _text(entry.get("description")),
        "image": image,
        "prep_time": None,
        "total_time": total,
        "servings": servings,
        "tags": tags,
        "source": "gousto",
        "source_url": url,
        "ingredients": _gousto_ingredients(entry.get("ingredients")),
        "steps": steps,
    }


async def _async_import_gousto(hass: HomeAssistant, url: str) -> dict[str, Any] | None:
    """Gousto's recipe pages are built in the browser, so read their recipe API instead."""
    slug = urlparse(url).path.rstrip("/").split("/")[-1]
    if not slug:
        return None
    session = async_get_clientsession(hass)
    try:
        async with session.get(GOUSTO_API.format(slug=slug), timeout=30) as resp:
            resp.raise_for_status()
            data = await resp.json(content_type=None)
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("Gousto API failed for %s: %s", slug, err)
        return None
    entry = ((data or {}).get("data") or {}).get("entry")
    if not isinstance(entry, dict) or not entry.get("title"):
        return None
    return recipe_from_gousto(entry, url)


async def async_import_url(hass: HomeAssistant, url: str) -> dict[str, Any]:
    if (urlparse(url).hostname or "").endswith("gousto.co.uk"):
        recipe = await _async_import_gousto(hass, url)
        if recipe:
            return recipe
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
