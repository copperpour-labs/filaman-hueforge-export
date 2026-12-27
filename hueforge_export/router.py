"""API of the HueForge export, mounted at /api/v1/hueforge-export."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import DBSession, PrincipalDep, RequirePermission
from app.core.cache import response_cache
from app.core.config import settings
from app.core.event_bus import event_bus
from app.models.filament import Filament, FilamentColor
from app.models.spool import Spool, SpoolStatus
from app.models.system_extra_field import SystemExtraField

from . import convert, store

router = APIRouter(prefix="/hueforge-export", tags=["Plugin: HueForge Export"])

TD_FIELD = "hueforge_td"
BRAND_FIELD = "hueforge_brand"
SKIP_FIELD = "hueforge_skip"
NOT_OWNED = ("empty", "archived")

FIELDS = (
    {"key": TD_FIELD, "label": "HueForge TD (mm)", "field_type": "number",
     "config": {"unit": "mm", "decimal_places": 2, "min_bound": 0, "max_bound": convert.MAX_TD}},
    {"key": BRAND_FIELD, "label": "HueForge brand", "field_type": "text", "config": None},
    {"key": SKIP_FIELD, "label": "Leave out of HueForge", "field_type": "checkbox", "config": None},
)


async def load_rows(db: AsyncSession) -> tuple[list[convert.Row], dict[int, str]]:
    """One row per filament with at least one spool that is neither empty nor archived."""
    owned = (
        select(Spool.filament_id)
        .join(SpoolStatus, Spool.status_id == SpoolStatus.id)
        .where(SpoolStatus.key.not_in(NOT_OWNED))
    )
    result = await db.execute(
        select(Filament)
        .where(Filament.id.in_(owned))
        .options(
            selectinload(Filament.manufacturer),
            selectinload(Filament.filament_colors).selectinload(FilamentColor.color),
        )
        .execution_options(populate_existing=True)
    )
    sources, manufacturers = [], {}
    for f in result.scalars():
        custom = f.custom_fields if isinstance(f.custom_fields, dict) else {}
        manufacturers[f.id] = f.manufacturer.name
        sources.append(
            convert.Source(
                id=f.id,
                token=f.record_token,
                manufacturer=f.manufacturer.name,
                designation=f.designation or "",
                material=f.material_type or "",
                subgroup=f.material_subgroup or "",
                finish=f.finish_type or "",
                color_name=f.manufacturer_color_name or "",
                colors=tuple(
                    (c.display_name_override or c.color.name, c.color.hex_code)
                    for c in sorted(f.filament_colors, key=lambda c: c.position)
                ),
                multicolor=f.color_mode != "single",
                td=custom.get(TD_FIELD),
                brand_override=str(custom.get(BRAND_FIELD) or ""),
                excluded=convert.parse_flag(custom.get(SKIP_FIELD)),
            )
        )
    return convert.build_rows(sources), manufacturers


@router.get("/preview")
async def preview(db: DBSession, principal: PrincipalDep) -> dict[str, Any]:
    rows, _ = await load_rows(db)
    keys = set(
        await db.scalars(
            select(SystemExtraField.key).where(
                SystemExtraField.target_type == "filament",
                SystemExtraField.key.in_([f["key"] for f in FIELDS]),
            )
        )
    )
    return {
        "fields_ready": len(keys) == len(FIELDS),
        "items": [
            {
                "id": r.id, "brand": r.brand, "default_brand": r.default_brand, "name": r.name,
                "type": r.type, "color": r.color, "td": r.td, "excluded": r.excluded,
                "problems": r.problems, "exported": r.exported,
            }
            for r in rows
        ],
    }


@router.get("/library.json")
async def download(db: DBSession, principal: PrincipalDep) -> Response:
    rows, _ = await load_rows(db)
    return Response(
        convert.library_bytes(rows, owned=True),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{convert.LIBRARY_STEM}.json"',
            "Cache-Control": "no-store",
        },
    )


class FilamentChange(BaseModel):
    """Only the fields that are sent are changed. None clears a value."""

    id: int
    td: float | None = Field(None, gt=0, le=convert.MAX_TD, allow_inf_nan=False)
    brand: str | None = Field(None, max_length=200)
    excluded: bool | None = None


class Changes(BaseModel):
    items: list[FilamentChange] = Field(min_length=1, max_length=5000)


@router.put("/filaments")
async def update_filaments(
    body: Changes, db: DBSession, principal=RequirePermission("filaments:update")
) -> dict[str, int]:
    changes = {item.id: item for item in body.items}
    result = await db.execute(select(Filament).where(Filament.id.in_(changes)).with_for_update())
    filaments = list(result.scalars())
    if len(filaments) != len(changes):
        raise HTTPException(404, detail={"code": "not_found", "message": "Filament not found"})
    for filament in filaments:
        change = changes[filament.id]
        # Copy: the other custom fields must survive, and SQLAlchemy must see a new value.
        custom = dict(filament.custom_fields or {})
        for sent, field, value in (
            ("td", TD_FIELD, change.td),
            ("brand", BRAND_FIELD, (change.brand or "").strip() or None),
            ("excluded", SKIP_FIELD, change.excluded or None),
        ):
            if sent not in change.model_fields_set:
                continue
            if value is None:
                custom.pop(field, None)
            else:
                custom[field] = value
        filament.custom_fields = custom or None
    await db.commit()
    await event_bus.publish({"event": "filaments_changed"})
    return {"updated": len(filaments)}


@router.post("/setup-fields")
async def setup_fields(db: DBSession, principal=RequirePermission("admin:system")) -> dict[str, bool]:
    """Show the values on FilaMan's own filament page too. No source: they stay editable there."""
    existing = set(
        await db.scalars(select(SystemExtraField.key).where(SystemExtraField.target_type == "filament"))
    )
    for field in FIELDS:
        if field["key"] not in existing:
            db.add(SystemExtraField(target_type="filament", **field))
    await db.commit()
    response_cache.delete("extra_fields:filament:all")
    response_cache.delete("extra_fields:all:all")
    return {"fields_ready": True}


class LibraryFile(BaseModel):
    Filaments: list[dict[str, Any]] = Field(max_length=20000)


@router.post("/match")
async def match(body: LibraryFile, db: DBSession, principal: PrincipalDep) -> dict[str, Any]:
    rows, manufacturers = await load_rows(db)
    return {"matches": convert.match_library(rows, manufacturers, body.Filaments)}


# --- Hosted library -------------------------------------------------------------------------


def _base_url(request: Request) -> str:
    """The address the caller used, so the manifest never points somewhere it cannot reach."""
    first = lambda name: request.headers.get(name, "").split(",")[0].strip()  # noqa: E731
    scheme = first("x-forwarded-proto") or request.url.scheme
    host = first("x-forwarded-host") or first("host") or request.url.netloc
    # FilaMan's own nginx forwards the host without its port. Only Host still has it then.
    if first("host").startswith(f"{host}:"):
        host = first("host")
    # PUBLIC_URL may carry a sub-path that the proxy strips, so prefer it for the same host.
    if urlsplit(settings.public_url).netloc.lower() == host.lower():
        return settings.public_url
    return f"{'https' if scheme == 'https' else 'http'}://{host}"


def _feed(request: Request, data: dict[str, Any]) -> dict[str, Any]:
    url = f"{_base_url(request)}/api/v1/hueforge-export/feed/{data['token']}/manifest.json"
    return {"enabled": data["enabled"], "url": url if data["enabled"] else None}


class FeedUpdate(BaseModel):
    enabled: bool
    new_address: bool = False


@router.get("/feed")
async def get_feed(request: Request, principal=RequirePermission("admin:plugins_manage")) -> dict[str, Any]:
    return _feed(request, store.load())


@router.put("/feed")
async def put_feed(
    body: FeedUpdate, request: Request, principal=RequirePermission("admin:plugins_manage")
) -> dict[str, Any]:
    return _feed(request, store.save(enabled=body.enabled, new_token=body.new_address))


# HueForge cannot sign in to FilaMan, so the secret in the address is the only key.
def _require_token(token: str) -> None:
    if not store.valid_token(token):
        raise HTTPException(404, detail="Not found")


@router.get("/feed/{token}/manifest.json")
async def feed_manifest(token: str, request: Request, db: DBSession) -> Response:
    _require_token(token)
    rows, _ = await load_rows(db)
    libraries_url = f"{_base_url(request)}/api/v1/hueforge-export/feed/{token}/libraries"
    return Response(
        json.dumps(convert.manifest(rows, libraries_url), indent=2),
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/feed/{token}/libraries/" + convert.LIBRARY_STEM + ".json")
async def feed_library(token: str, db: DBSession) -> Response:
    _require_token(token)
    rows, _ = await load_rows(db)
    return Response(
        convert.library_bytes(rows, owned=False), media_type="application/json", headers={"Cache-Control": "no-store"}
    )
