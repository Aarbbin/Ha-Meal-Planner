"""Maps a Gousto recipe API response (shape as used by recipe-scrapers' GoustoJson). Run: python tests/test_gousto.py"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "custom_components"))
from meal_planner.importers import recipe_from_gousto  # noqa: E402
from meal_planner.store import normalize_recipe  # noqa: E402

entry = json.loads((Path(__file__).parent / "gousto_sample.json").read_text())["data"]["entry"]
r = normalize_recipe(recipe_from_gousto(entry, "https://www.gousto.co.uk/cookbook/recipes/x"))
checks = {
    "name": r["name"] == "Malaysian-Style Coconut Meat-Free Chicken With Pickled Cucumber",
    "description": r["description"] == "A fragrant, creamy curry with a tangy pickle.",
    "time and servings (2-person box)": (r["total_time"], r["servings"]) == (35, 2),
    "image": r["image"].endswith("1930.jpg"),
    "tags": r["tags"] == ["Plant-based", "Asian"],
    "ingredients": [(i["quantity"], i["unit"], i["name"]) for i in r["ingredients"]]
    == [(50, "g", "solid creamed coconut"), (15, "ml", "soy sauce"), (0.5, None, "cucumber"), (3, None, "garlic cloves")],
    "steps in order, sentences split": [s["text"] for s in r["steps"]]
    == ["Add the rice and 300ml [600ml] cold water to a pot. Bring to the boil!", "Bash the lemongrass. Chop the shallots."],
    "step image": r["steps"][1]["image"] == "https://img/s2-750.jpg",
    "source": r["source"] == "gousto",
}
for name, ok in checks.items():
    print(("PASS " if ok else "FAIL ") + name)
assert all(checks.values()), r

# Newer Gousto labels: "Name (130g)", "Name x2", and an extra "x0" copy for another box size.
labels = ["Tomato x2", "White basmati rice (130g)", "White basmati rice x0 (65g)", "Ground cumin x0 (1tsp)",
          "Ground cumin (2tsp)", "Vegetable stock mix x0 (5.5g)", "Intense vegetable stock mix (5.5g)",
          "Garam masala (1tbsp)", "Cardamom pod x6", "Red onion", "Red onion"]
r2 = normalize_recipe(recipe_from_gousto({"title": "Curry", "ingredients": [{"label": l} for l in labels]}, "u"))
got = [(i["quantity"], i["unit"], i["name"]) for i in r2["ingredients"]]
want = [(2, None, "Tomato"), (130, "g", "White basmati rice"), (2, "tsp", "Ground cumin"),
        (5.5, "g", "Intense vegetable stock mix"), (1, "tbsp", "Garam masala"), (6, None, "Cardamom pod"),
        (None, None, "Red onion")]
print(("PASS " if got == want else "FAIL ") + "no duplicate or x0 ingredients, amounts parsed")
assert got == want, got
