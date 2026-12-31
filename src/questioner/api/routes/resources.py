"""A space's resources."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field

from ... import extract, interviews
from ..deps import Strict, Svc, decode_upload, resource_or_404, space_or_404

router = APIRouter()


ResourceKind = Literal["", "cv"]


class ResourceIn(Strict):
    title: str = Field(default="", max_length=200)
    text: str = Field(min_length=1, max_length=200_000)
    use_by_default: bool = True
    kind: ResourceKind = ""  # "cv": this interview's CV (replaces the one it had)


class ResourcePatch(Strict):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    text: str | None = Field(default=None, min_length=1, max_length=200_000)
    use_by_default: bool | None = None
    general: bool | None = None  # generally useful: found first in the library
    kind: ResourceKind | None = None


class FileIn(Strict):
    filename: str = Field(min_length=1, max_length=200)
    data_base64: str = Field(min_length=1, max_length=21_000_000)
    title: str = Field(default="", max_length=200)
    use_by_default: bool = True
    kind: ResourceKind = ""


@router.post("/api/spaces/{space_id}/resources")
def add_resource(svc: Svc, space_id: int, body: ResourceIn) -> dict[str, Any]:
    space_or_404(svc, space_id)
    title = body.title.strip() or body.text.strip().splitlines()[0][:60]
    return {"resource": svc.store.add_resource(space_id, title, body.text.strip(), use_by_default=body.use_by_default)}


@router.post("/api/spaces/{space_id}/resources/upload")
def upload_resource(svc: Svc, space_id: int, body: FileIn) -> dict[str, Any]:
    space_or_404(svc, space_id)
    try:
        text = extract.text_from_file(body.filename, decode_upload(body.data_base64))
    except extract.ExtractError as e:
        raise HTTPException(422, str(e)) from e
    title = body.title.strip() or Path(body.filename).stem
    return {"resource": svc.store.add_resource(space_id, title, text, filename=body.filename,
                                               use_by_default=body.use_by_default)}


@router.put("/api/resources/{res_id}")
def put_resource(svc: Svc, res_id: int, body: ResourcePatch) -> dict[str, Any]:
    res = resource_or_404(svc, res_id)
    v = body.model_dump(exclude_none=True)
    if v.get("kind") == "cv" and res.get("role_id"):
        interviews.set_cv(svc.store, res["role_id"], resource_id=res_id)  # an interview has one CV
    return {"resource": svc.store.update_resource(res_id, v)}


@router.delete("/api/resources/{res_id}")
def delete_resource(svc: Svc, res_id: int) -> dict[str, Any]:
    resource_or_404(svc, res_id)
    svc.store.delete_resource(res_id)
    return {"ok": True}
