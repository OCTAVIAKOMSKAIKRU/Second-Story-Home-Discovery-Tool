import pandas as pd

from logic import area as AR


def _areas():
    return pd.DataFrame({"suburb_key": list("abcdef"), "within_budget": [3, 0, 5, 2, 1, 4], "listings": [5, 2, 6, 3, 2, 4],
                         "km_Sandton": [12.0, 1.0, 30.0, 5.0, None, 20.0], "health": [1, 2, 3, 4, 5, 6]})


def test_best_for_hub_puts_closest_affordable_first_and_skips_unaffordable():
    got = AR.best_for(_areas(), "Sandton")["suburb_key"].tolist()
    assert got == ["d", "a", "f", "c", "e"]           # b has nothing in budget; e has no distance, so last
    assert AR.best_for(_areas(), AR.REMOTE)["suburb_key"].tolist()[0] == "c"   # most homes in budget


def test_relative_labels_against_other_suburbs():
    a = _areas()
    assert AR.relative(a, "health", 6) == "more than most"
    assert AR.relative(a, "health", 1) == "fewer than most"
    assert AR.relative(a.head(3), "health", 2) == ""    # too few suburbs to compare
