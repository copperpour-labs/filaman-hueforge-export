import hashlib
import json

import pytest

from hueforge_export import convert as c

TOKEN = "0123456789abcdef0123456789abcdef"


def source(id=1, **values):
    base = dict(token=f"{id:032x}", manufacturer="Sunlu", designation="PLA Red", material="PLA",
                color_name="Red", colors=(("Red", "#FF0000"),), td=4)
    return c.Source(id=id, **{**base, **values})


def row(**values):
    return c.build_rows([source(**values)])[0]


def test_entry_has_the_seven_hueforge_fields():
    assert row(token=TOKEN, subgroup="Matte", colors=(("Red", "#FF00AA80"),)).entry(owned=True) == {
        "Brand": "Sunlu Matte", "Color": "#ff00aa", "Name": "Red", "Owned": True, "Transmissivity": 4.0,
        "Type": "PLA", "uuid": "{01234567-89ab-cdef-0123-456789abcdef}",
    }


@pytest.mark.parametrize("subgroup, brand", [
    ("", "Sunlu"), ("Matte", "Sunlu Matte"), ("PLA Matte", "Sunlu Matte"), ("PLA", "Sunlu"),
    ("Sunlu Meta", "Sunlu Meta"), ("sunlu", "Sunlu"),
])
def test_brand_includes_the_product_line(subgroup, brand):
    assert row(subgroup=subgroup).brand == brand


def test_brand_override_and_name_fallbacks():
    assert row(subgroup="Matte", brand_override=" My line ").brand == "My line"
    assert row(color_name="", colors=(("Ruby", "#ff0000"),)).name == "Ruby"
    assert row(color_name="", colors=()).name == "PLA Red"


@pytest.mark.parametrize("value, td", [
    (1.5, 1.5), ("1,5", 1.5), (None, None), (0, None), (-1, None), ("x", None), (True, None),
    (float("nan"), None), (float("inf"), None), (101, None),
])
def test_td(value, td):
    assert c.parse_td(value) == td


@pytest.mark.parametrize("value, flag", [
    (True, True), ("true", True), (False, False), ("false", False), (None, False), ("", False), (0, False),
])
def test_flag(value, flag):
    assert c.parse_flag(value) is flag


def test_incomplete_filaments_are_not_exported():
    rows = c.build_rows([
        source(1), source(2, td=None, color_name="A"), source(3, colors=(), color_name="B"),
        source(4, multicolor=True, color_name="C"), source(5, excluded=True, color_name="D"),
        source(6, colors=(("x", "#111111"), ("y", "#222222")), color_name="E"),
    ])
    assert [r.id for r in rows if r.exported] == [1]
    assert {r.id: r.problems for r in rows} == {
        1: [], 2: ["no_td"], 3: ["no_color"], 4: ["multicolor"], 5: [], 6: ["multicolor"]}


def test_same_names_are_told_apart():
    assert {r.name for r in c.build_rows([source(1, finish="matte"), source(2, finish="silk")])} == {
        "Red (matte)", "Red (silk)"}
    assert {r.name for r in c.build_rows([source(1), source(2)])} == {"Red (#1)", "Red (#2)"}
    assert {r.name for r in c.build_rows([source(1, subgroup="Matte"), source(2, subgroup="Silk")])} == {"Red"}


def test_manifest_describes_the_served_bytes():
    rows = c.build_rows([source(1), source(2, td=None, color_name="Grün")])
    body, library = c.library_bytes(rows, owned=False), c.manifest(rows, "http://nas:8000/libs/")["libraries"][0]
    assert library["sha256"] == hashlib.sha256(body).hexdigest() and b"\r" not in body
    assert library["filament_count"] == len(json.loads(body)["Filaments"]) == 1
    assert json.loads(body)["Filaments"][0]["Owned"] is False
    assert library["url"] == "http://nas:8000/libs/filaman-inventory.json"


def test_match_library():
    rows = c.build_rows([source(1, subgroup="Matte", td=None), source(2, color_name="Blue", td=None)])
    entries = [
        {"Brand": "SUNLU matte", "Name": "red", "Type": "PLA", "Transmissivity": 3, "Color": "#ff0000"},
        {"Brand": "Sunlu Meta", "Name": "Blue", "Type": "PLA", "Transmissivity": 5},
        {"Brand": "Sunlu", "Name": "Blue", "Type": "PLA+", "Transmissivity": 9},
        {"Brand": "Other", "Name": "Blue", "Type": "PLA", "Transmissivity": 7},
        {"Name": None, "Transmissivity": "bad"},
    ]
    found = c.match_library(rows, {1: "Sunlu", 2: "Sunlu"}, entries)
    assert [(m["id"], m["td"], m["confidence"]) for m in found] == [
        (2, 5, "likely"), (1, 3, "exact")]  # rows are sorted by brand


def test_match_with_conflicting_tds_is_never_exact():
    entries = [{"Brand": "Sunlu", "Name": "Red", "Type": "PLA", "Transmissivity": t} for t in (3, 4)]
    found = c.match_library(c.build_rows([source(1)]), {1: "Sunlu"}, entries)
    assert [m["confidence"] for m in found] == ["likely", "likely"]
