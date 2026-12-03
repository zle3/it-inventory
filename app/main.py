from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse

from app.db import Base, engine
from app.routers import auth, devices, imports, people, reports
from app.migrate import upgrade_to_head
from app.routers import guideline, health, purchasing, reviews, settings, supplies, theme, tickets
from fastapi.middleware.trustedhost import TrustedHostMiddleware

from app.config import ALLOWED_HOSTS
from app.security import CrossSiteMiddleware, SecurityHeadersMiddleware


@asynccontextmanager
async def lifespan(app):
    upgrade_to_head(engine)  # Alembic migrations (migrations/), not create_all
    yield


app = FastAPI(title="IT Inventory", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
for r in (auth, devices, imports, people, reports, reviews, theme, supplies, guideline, settings, purchasing, tickets):
    app.include_router(r.router)
app.include_router(health.router)
app.add_middleware(CrossSiteMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)


@app.get("/")
def home():
    return RedirectResponse("/devices", status_code=303)
