"""IT Purchasing Guideline pages: releases overview, draft (HTML and .docx, marked DRAFT), editable sections
and version, publish (with a confirmation page) and published releases (HTML and the stored .docx).

Published releases are read-only: this router has no route that changes or deletes one.
"""
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app import guideline, site_settings
from app.auth import require_login
from app.db import get_db
from app.models import GuidelineRelease, GuidelineSection
from app.web import templates

router = APIRouter()
BASE = "/templates/guideline"
OLD_BASE = "/supplies/guideline"
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
KINDS = {"text": "Text", "supplies": "Text, then the default supply items"}


def _releases(db):
    return sorted(db.scalars(select(GuidelineRelease)), key=lambda r: guideline.version_key(r.version), reverse=True)


def _filename(title: str, version: str, suffix: str = "") -> str:
    name = re.sub(r"[^A-Za-z0-9 ._-]+", "", f"{title} v{version}{suffix}").strip() or "guideline"
    return name + ".docx"


def _docx_response(content: bytes, filename: str) -> Response:
    return Response(content, media_type=DOCX_TYPE, headers={
        "Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


def _version_error(db, version: str) -> str | None:
    if not guideline.VERSION_RE.match(version):
        return "Version must look like 1.0.2 (numbers separated by dots)."
    last = guideline.latest_release(db)
    if last and guideline.version_key(version) <= guideline.version_key(last.version):
        return f"Version must be higher than the last published version ({last.version})."
    return None


def _overview(db):
    snap = guideline.snapshot(db)
    last = guideline.latest_release(db)
    return snap, last, guideline.changes(last.snapshot if last else None, snap)


@router.get(BASE)
def overview(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    snap, last, diff = _overview(db)
    db.commit()  # get_meta may have created the meta row
    published = request.query_params.get("published", "")
    return templates.TemplateResponse(request, "guideline/overview.html", {
        "snap": snap, "last": last, "diff": diff, "releases": _releases(db),
        "item_count": sum(len(g["items"]) for g in snap["supplies"]),
        "published": db.get(GuidelineRelease, int(published)) if published.isdigit() else None,
    })


@router.get(BASE + "/draft")
def draft_page(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    snap = guideline.snapshot(db)
    db.commit()
    when = guideline.today()
    return templates.TemplateResponse(request, "guideline/document.html", {
        "doc": guideline.view(snap, when), "final": False, "when": when,
        "version_line": guideline.version_line(snap["version"], False, when),
        "mark": f"{guideline.DRAFT_MARK} — generated {guideline.us_date(when)}",
        "docx_url": BASE + "/draft.docx",
    })


@router.get(BASE + "/draft.docx")
def draft_docx(db=Depends(get_db), user: str = Depends(require_login)):
    snap = guideline.snapshot(db)
    db.commit()
    when = guideline.today()
    content = guideline.render_docx(snap, final=False, when=when, author=site_settings.get(db, "guideline_author"))
    return _docx_response(content, _filename(snap["title"], snap["version"], f" DRAFT {when.isoformat()}"))


def _get_release(db, release_id: int) -> GuidelineRelease:
    r = db.get(GuidelineRelease, release_id)
    if r is None:
        raise HTTPException(404, "Release not found")
    return r


@router.get(BASE + "/releases/{release_id:int}")
def release_page(release_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    r = _get_release(db, release_id)
    return templates.TemplateResponse(request, "guideline/document.html", {
        "doc": guideline.view(r.snapshot, r.published_at), "final": True, "when": r.published_at,
        "version_line": guideline.version_line(r.version, True, r.published_at), "mark": "",
        "docx_url": f"{BASE}/releases/{r.id}.docx", "release": r,
    })


@router.get(BASE + "/releases/{release_id:int}.docx")
def release_docx(release_id: int, db=Depends(get_db), user: str = Depends(require_login)):
    r = _get_release(db, release_id)
    return _docx_response(r.docx, _filename(r.title, r.version))


# ---------------------------------------------------------------- editing the draft

def _edit_page(request, db, meta_values=None, errors=None, status_code=200):
    meta = guideline.get_meta(db)
    sections = list(db.scalars(select(GuidelineSection).order_by(GuidelineSection.position, GuidelineSection.id)))
    db.commit()
    return templates.TemplateResponse(request, "guideline/edit.html", {
        "meta": meta_values or {"title": meta.title, "version": meta.version, "change_note": meta.change_note or ""},
        "errors": errors or [], "sections": sections, "kinds": KINDS, "last": guideline.latest_release(db),
        "saved": request.query_params.get("saved") == "1",
    }, status_code=status_code)


@router.get(BASE + "/edit")
def edit_page(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    return _edit_page(request, db)


@router.post(BASE + "/meta")
async def save_meta(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    form = await request.form()
    values = {k: (form.get(k) or "").strip() for k in ("title", "version", "change_note")}
    errors = []
    if not values["title"] or len(values["title"]) > 200:
        errors.append("Title is required (at most 200 characters).")
    if err := _version_error(db, values["version"]):
        errors.append(err)
    if len(values["change_note"]) > 2000:
        errors.append("Change note: at most 2000 characters.")
    if errors:
        return _edit_page(request, db, values, errors, 400)
    meta = guideline.get_meta(db)
    meta.title, meta.version, meta.change_note = values["title"], values["version"], values["change_note"] or None
    db.commit()
    return RedirectResponse(BASE + "/edit?saved=1", status_code=303)


def _section_form(request, section, values, errors=None, status_code=200):
    return templates.TemplateResponse(request, "guideline/section_form.html", {
        "section": section, "values": values, "errors": errors or [], "kinds": KINDS,
    }, status_code=status_code)


def _parse_section(db, form, section_id=None):
    values = {"heading": (form.get("heading") or "").strip(), "body": (form.get("body") or "").replace("\r\n", "\n"),
              "level": 2 if form.get("level") == "2" else 1,
              "kind": form.get("kind") if form.get("kind") in KINDS else "text"}
    errors = []
    if not values["heading"] or len(values["heading"]) > 200:
        errors.append("Heading is required (at most 200 characters).")
    if len(values["body"]) > 50_000:
        errors.append("Text: at most 50,000 characters.")
    if values["kind"] == "supplies":
        other = select(GuidelineSection.id).where(GuidelineSection.kind == "supplies")
        if section_id is not None:
            other = other.where(GuidelineSection.id != section_id)
        if db.scalar(other) is not None:
            errors.append("Only one section can list the default supply items.")
    return values, errors


@router.get(BASE + "/sections/new")
def new_section(request: Request, user: str = Depends(require_login)):
    return _section_form(request, None, {"heading": "", "body": "", "level": 1, "kind": "text"})


@router.post(BASE + "/sections")
async def create_section(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    values, errors = _parse_section(db, await request.form())
    if errors:
        return _section_form(request, None, values, errors, 400)
    top = db.scalar(select(func.max(GuidelineSection.position))) or 0
    db.add(GuidelineSection(**values, position=top + 1))
    db.commit()
    return RedirectResponse(BASE + "/edit?saved=1#sections", status_code=303)


def _get_section(db, section_id) -> GuidelineSection:
    s = db.get(GuidelineSection, section_id)
    if s is None:
        raise HTTPException(404, "Section not found")
    return s


@router.get(BASE + "/sections/{section_id:int}")
def edit_section(section_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    s = _get_section(db, section_id)
    return _section_form(request, s, {"heading": s.heading, "body": s.body, "level": s.level, "kind": s.kind})


@router.post(BASE + "/sections/{section_id:int}")
async def update_section(section_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    s = _get_section(db, section_id)
    values, errors = _parse_section(db, await request.form(), section_id=s.id)
    if errors:
        return _section_form(request, s, values, errors, 400)
    for k, v in values.items():
        setattr(s, k, v)
    db.commit()
    return RedirectResponse(BASE + f"/edit?saved=1#section-{s.id}", status_code=303)


@router.post(BASE + "/sections/{section_id:int}/move")
async def move_section(section_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    s = _get_section(db, section_id)
    up = (await request.form()).get("dir") == "up"
    ordered = list(db.scalars(select(GuidelineSection).order_by(GuidelineSection.position, GuidelineSection.id)))
    i = ordered.index(s)
    j = i - 1 if up else i + 1
    if 0 <= j < len(ordered):
        ordered[i], ordered[j] = ordered[j], ordered[i]
        for pos, sec in enumerate(ordered, 1):
            sec.position = pos
        db.commit()
    return RedirectResponse(BASE + f"/edit#section-{s.id}", status_code=303)


@router.post(BASE + "/sections/{section_id:int}/delete")
async def delete_section(section_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    """Removes a section from the draft only; published releases keep their own copy."""
    s = _get_section(db, section_id)
    if (await request.form()).get("confirm") != "yes":
        return RedirectResponse(BASE + f"/sections/{s.id}", status_code=303)
    db.delete(s)
    db.commit()
    return RedirectResponse(BASE + "/edit?saved=1#sections", status_code=303)


# ---------------------------------------------------------------- publish

def _publish_page(request, db, error=None, status_code=200):
    snap, last, diff = _overview(db)
    db.commit()
    return templates.TemplateResponse(request, "guideline/publish.html", {
        "snap": snap, "last": last, "diff": diff, "error": error or _version_error(db, snap["version"]),
        "item_count": sum(len(g["items"]) for g in snap["supplies"]),
    }, status_code=status_code)


@router.get(BASE + "/publish")
def publish_confirm(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    return _publish_page(request, db)


@router.post(BASE + "/publish")
async def publish(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    form = await request.form()
    if form.get("confirm") != "yes":
        return _publish_page(request, db, "Tick the box to confirm you reviewed the draft.", 400)
    try:
        release = guideline.publish(db, user, (form.get("version") or "").strip())
        db.commit()
    except guideline.PublishError as e:
        db.rollback()
        return _publish_page(request, db, str(e), 400)
    except IntegrityError:  # the same version published at the same moment from another tab
        db.rollback()
        return _publish_page(request, db, "That version is already published. Set a higher version.", 400)
    return RedirectResponse(f"{BASE}?published={release.id}", status_code=303)


# ---------------------------------------------------------------- templates landing page and old URLs

@router.get("/templates")
def templates_page(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    releases = _releases(db)
    return templates.TemplateResponse(request, "guideline/index.html", {
        "latest": releases[0] if releases else None, "releases": releases, "base": BASE})


@router.api_route(OLD_BASE + "{rest:path}", methods=["GET", "POST"], include_in_schema=False)
def old_guideline_urls(request: Request, rest: str = "", user: str = Depends(require_login)):
    """The guideline moved from /supplies/guideline to /templates/guideline. 308 keeps the method (POST) and body."""
    if rest and not rest.startswith("/"):
        raise HTTPException(404)
    url = BASE + rest + (("?" + request.url.query) if request.url.query else "")
    return RedirectResponse(url, status_code=308)
