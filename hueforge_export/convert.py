"""FilaMan filament -> HueForge library entry. No FilaMan imports, so it can be tested alone."""

from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

SOURCE_NAME = "FilaMan Inventory"
LIBRARY_STEM = "filaman-inventory"
MAX_TD = 100.0

_HEX = re.compile(r"#?([0-9a-fA-F]{6})(?:[0-9a-fA-F]{2})?")


@dataclass
class Source:
    """What the export needs to know about one filament."""

    id: int
    token: str
    manufacturer: str
    designation: str
    material: str
    subgroup: str = ""
    finish: str = ""
    color_name: str = ""
    colors: tuple[tuple[str, str], ...] = ()  # (name, hex) in FilaMan's order
    multicolor: bool = False
    td: Any = None
    brand_override: str = ""
    excluded: bool = False


@dataclass
class Row:
    id: int
    uuid: str
    brand: str
    default_brand: str
    name: str
    type: str
    color: str | None
    td: float | None
    excluded: bool
    problems: list[str]

    @property
    def exported(self) -> bool:
        return not self.excluded and not self.problems

    def entry(self, *, owned: bool) -> dict[str, Any]:
        return {
            "Brand": self.brand,
            "Color": self.color,
            "Name": self.name,
            "Owned": owned,
            "Transmissivity": self.td,
            "Type": self.type,
            "uuid": self.uuid,
        }


def parse_td(value: Any) -> float | None:
    """A usable TD in millimeters, or None. Accepts "1,5" as typed in some locales."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value.strip().replace(",", ".") if isinstance(value, str) else value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and 0 < number <= MAX_TD else None


def parse_flag(value: Any) -> bool:
    """FilaMan's own filament form stores checkboxes as "true" and "false", this plugin as True."""
    return value is True or value == "true"


def parse_color(value: Any) -> str | None:
    match = _HEX.fullmatch(value.strip()) if isinstance(value, str) else None
    return f"#{match[1].lower()}" if match else None


def key(text: Any) -> str:
    """Compare names loosely: "Poly Lite", "PolyLite" and "polylite" agree. "+" is kept (PLA+)."""
    return "".join(c for c in str(text or "").casefold() if c.isalnum() or c == "+")


def default_brand(manufacturer: str, subgroup: str, material: str) -> str:
    """Manufacturer plus product line, HueForge's own convention ("Sunlu Matte")."""
    line = " ".join(subgroup.split())
    if material and line.casefold().startswith(material.casefold() + " "):
        line = line[len(material) + 1 :]
    if not line or key(line) == key(material) or key(line) in key(manufacturer):
        return manufacturer
    if key(line).startswith(key(manufacturer)):
        return line
    return f"{manufacturer} {line}"


def build_rows(sources: list[Source]) -> list[Row]:
    rows: list[Row] = []
    by_id = {s.id: s for s in sources}
    for s in sources:
        color_name, color_hex = s.colors[0] if s.colors else ("", "")
        color = parse_color(color_hex)
        td = parse_td(s.td)
        problems = []
        if s.multicolor or len(s.colors) > 1:
            problems.append("multicolor")
        elif color is None:
            problems.append("no_color")
        if td is None:
            problems.append("no_td")
        standard = default_brand(s.manufacturer.strip(), s.subgroup, s.material.strip())
        rows.append(
            Row(
                id=s.id,
                uuid="{" + str(uuid.UUID(hex=s.token)) + "}",
                brand=s.brand_override.strip() or standard,
                default_brand=standard,
                name=s.color_name.strip() or color_name.strip() or s.designation.strip(),
                type=s.material.strip(),
                color=color,
                td=td,
                excluded=s.excluded,
                problems=problems,
            )
        )

    # HueForge may fall back to matching by name, so no two entries may look the same.
    groups: dict[tuple[str, str, str], list[Row]] = defaultdict(list)
    for row in rows:
        groups[(key(row.brand), key(row.type), key(row.name))].append(row)
    for group in groups.values():
        if len(group) < 2:
            continue
        for attribute in ("finish", "designation"):
            labels = [getattr(by_id[r.id], attribute).strip() for r in group]
            if all(labels) and len({key(label) for label in labels}) == len(group):
                break
        else:
            labels = [f"#{r.id}" for r in group]
        for row, label in zip(group, labels, strict=True):
            row.name = f"{row.name} ({label})"
    return sorted(rows, key=lambda r: (r.brand.casefold(), r.type.casefold(), r.name.casefold(), r.id))


def library_bytes(rows: list[Row], *, owned: bool) -> bytes:
    """The hosted library passes owned=False: HueForge keeps its own owned marks for subscribed
    libraries, and asks to save changes on exit when the file says otherwise."""
    entries = [row.entry(owned=owned) for row in rows if row.exported]
    return (json.dumps({"Filaments": entries}, indent=2, ensure_ascii=False) + "\n").encode()


def manifest(rows: list[Row], libraries_url: str) -> dict[str, Any]:
    """Same fields as HueForge's community library template."""
    body = library_bytes(rows, owned=False)
    filename = f"{LIBRARY_STEM}.json"
    return {
        "source_name": SOURCE_NAME,
        "libraries": [
            {
                "name": LIBRARY_STEM,
                "filename": filename,
                "category": "community",
                "url": f"{libraries_url.rstrip('/')}/{quote(filename)}",
                "sha256": hashlib.sha256(body).hexdigest(),
                "filament_count": sum(row.exported for row in rows),
            }
        ],
    }


def match_library(rows: list[Row], manufacturers: dict[int, str], entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Suggest TDs from a HueForge library. Nothing is saved here.

    "exact": same id, or same brand, type and name. "likely": same type and name, and the
    HueForge brand starts with the manufacturer, so the product line still needs a human look.
    """
    usable = []
    for entry in entries:
        td = parse_td(entry.get("Transmissivity"))
        if td is not None:
            usable.append((entry, td, key(entry.get("Brand")), key(entry.get("Type")), key(entry.get("Name"))))

    found = []
    for row in rows:
        maker = key(manufacturers.get(row.id))
        same_id = [u for u in usable if str(u[0].get("uuid", "")).strip("{}").lower() == row.uuid.strip("{}")]
        same_kind = [u for u in usable if u[3] == key(row.type) and u[4] == key(row.name)]
        exact = same_id or [u for u in same_kind if u[2] == key(row.brand)]
        candidates = exact or [u for u in same_kind if maker and u[2].startswith(maker)]
        for entry, td, *_ in candidates[:5]:
            found.append(
                {
                    "id": row.id,
                    "confidence": "exact" if exact and len({u[1] for u in exact}) == 1 else "likely",
                    "td": td,
                    "brand": str(entry.get("Brand") or ""),
                    "name": str(entry.get("Name") or ""),
                    "type": str(entry.get("Type") or ""),
                    "color": parse_color(entry.get("Color")),
                }
            )
            if exact and len({u[1] for u in exact}) == 1:
                break
    return found
