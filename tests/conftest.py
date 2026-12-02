"""Test harness: in-memory SQLite, login bypassed, a throwaway data key. Fake people only."""
import os

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["LENOVO_LOOKUP"] = "0"
os.environ["ALLOWED_HOSTS"] = "localhost,127.0.0.1,testserver"

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import crypto
from app.auth import require_login
from app.db import Base, get_db
from app.main import app


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()


@pytest.fixture
def client(db):
    crypto.set_key(b"k" * 32)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_login] = lambda: "admin"
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    crypto.set_key(None)
