"""GET /health: no login, no data. Only status, app version and the schema revision in the database."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import version
from app.db import get_db
from app.migrate import current_revision

router = APIRouter()


@router.get("/health")
def health(db: Session = Depends(get_db)):
    try:
        schema = current_revision(db.connection())
        status = "ok"
    except Exception:  # never echo database errors; they could contain data
        schema, status = None, "error"
    return {"status": status, "version": version.APP_VERSION, "schema": schema}
