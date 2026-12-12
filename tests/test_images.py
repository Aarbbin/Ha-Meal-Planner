"""Checks the dish-photo picker on synthetic HelloFresh-style cards.

Run: python tests/make_cards.py /tmp/cards/ && python tests/test_images.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "custom_components"))
from meal_planner.images import pick_dish_photo  # noqa: E402

P = [Path("/tmp/cards/back.jpg"), Path("/tmp/cards/front.jpg")]
FOOD = (0.0, 0.0, 1.0, 0.4625)
cases = {
    "AI right": ((1, [0, 0, 1, 0.46]), (1, (0.0, 0.0, 1.0, 0.46))),
    "AI picked the steps side": ((0, [0.03, 0.04, 0.3, 0.22]), (1, FOOD)),
    "AI gave nothing": ((None, None), (1, FOOD)),
    "AI boxed the text": ((1, [0.04, 0.5, 0.6, 0.95]), (1, FOOD)),
}
for name, (args, want) in cases.items():
    got = pick_dish_photo(P, *args)
    print(("PASS " if got == want else "FAIL ") + name, got)
    assert got == want
