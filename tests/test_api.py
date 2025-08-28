import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession       # from SQLModel
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker  # from SQLAlchemy

from app.main import app
from app.deps import get_session


@pytest_asyncio.fixture
async def test_db(tmp_path):
    # fresh temp DB each run
    db_url = f"sqlite+aiosqlite:///{tmp_path/'test.db'}"
    engine = create_async_engine(db_url, future=True, echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)

    SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _override():
        async with SessionLocal() as session:
            yield session

    app.dependency_overrides[get_session] = _override
    try:
        yield
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_and_redirect(test_db):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # create code
        r = await ac.post("/links", json={"code": "gh", "target": "https://github.com"})
        assert r.status_code == 201

        # redirect
        r2 = await ac.get("/gh", follow_redirects=False)
        assert r2.status_code == 307
        assert r2.headers["location"].startswith("https://github.com")

        # check metrics
        r3 = await ac.get("/links/gh")
        assert r3.json()["clicks"] >= 1
