import os
import asyncio
import pytest
import httpx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from httpx import ASGITransport

# Set testing database URL before importing database module
TEST_DB_URL = "sqlite+aiosqlite:///./test_temp.db"

# Import settings and override the DATABASE_URL
from app.core.config import settings
settings.DATABASE_URL = TEST_DB_URL

from app.core.database import Base, get_db
from app.main import app

# Create test engine and sessionmaker
test_engine = create_async_engine(
    TEST_DB_URL, 
    connect_args={"timeout": 30},
    pool_pre_ping=True
)
TestSessionLocal = async_sessionmaker(
    bind=test_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

# Override the FastAPI db dependency
async def override_get_db():
    async with TestSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()

app.dependency_overrides[get_db] = override_get_db

@pytest.fixture(scope="module")
def anyio_backend():
    """
    Specify default backend for anyio.
    """
    return "asyncio"

@pytest.fixture(scope="module", autouse=True)
async def setup_database():
    """
    Sets up tables before testing and cleans up/deletes the DB file after.
    """
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await test_engine.dispose()
    
    # Remove test file
    if os.path.exists("./test_temp.db"):
        os.remove("./test_temp.db")

@pytest.fixture
async def client():
    """
    Yields an HTTPX AsyncClient for API testing.
    """
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


# ==============================================================================
# INTEGRATION & CONCURRENCY TESTS
# ==============================================================================

@pytest.mark.anyio
async def test_health(client: httpx.AsyncClient):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}

@pytest.mark.anyio
async def test_chat_encryption_flow(client: httpx.AsyncClient):
    # 1. Create two test users
    user1_res = await client.post("/users", json={"id": 101, "username": "user1", "email": "user1@test.com"})
    user2_res = await client.post("/users", json={"id": 102, "username": "user2", "email": "user2@test.com"})
    assert user1_res.status_code == 201
    assert user2_res.status_code == 201

    # 2. Create a chat session (generates session key)
    session_res = await client.post("/sessions", json={"user1_id": 101, "user2_id": 102, "context_type": "DIRECT"})
    assert session_res.status_code == 201
    session_id = session_res.json()["id"]

    # 3. Send an encrypted message
    msg_text = "This is a super secure password: MyPassword123"
    msg_res = await client.post("/messages", json={
        "session_id": session_id,
        "sender_id": 101,
        "text": msg_text
    })
    assert msg_res.status_code == 201
    
    # Response contains decrypted text transparently
    assert msg_res.json()["text"] == msg_text

    # 4. Query DB directly using raw SQL and verify database text is encrypted
    async with TestSessionLocal() as db:
        result = await db.execute(text("SELECT text FROM messages WHERE session_id = :sid"), {"sid": session_id})
        raw_rows = result.fetchall()
        assert len(raw_rows) == 1
        ciphertext = raw_rows[0][0]
        # Assert database content is ciphertext and does not expose the raw message
        assert ciphertext != msg_text
        assert "secure" not in ciphertext
        assert "MyPassword123" not in ciphertext

    # 5. Fetch message history
    history_res = await client.get(f"/sessions/{session_id}/messages?user_id=101")
    assert history_res.status_code == 200
    messages = history_res.json()
    assert len(messages) == 1
    assert messages[0]["text"] == msg_text

    # 6. Soft delete message for user 1
    msg_id = messages[0]["id"]
    del_res = await client.delete(f"/messages/{msg_id}?user_id=101")
    assert del_res.status_code == 204

    # User 1 should no longer see it
    history_u1 = await client.get(f"/sessions/{session_id}/messages?user_id=101")
    assert len(history_u1.json()) == 0

    # User 2 should still see it
    history_u2 = await client.get(f"/sessions/{session_id}/messages?user_id=102")
    assert len(history_u2.json()) == 1
    assert history_u2.json()[0]["text"] == msg_text


@pytest.mark.anyio
async def test_concurrency(client: httpx.AsyncClient):
    """
    Concurrency test spawning 50 concurrent writes to verify thread-safe
    key resolution, session transactions, and decryption accuracy.
    """
    # Create test users
    await client.post("/users", json={"id": 201, "username": "userA", "email": "userA@test.com"})
    await client.post("/users", json={"id": 202, "username": "userB", "email": "userB@test.com"})

    # Create session
    session_res = await client.post("/sessions", json={"user1_id": 201, "user2_id": 202, "context_type": "DIRECT"})
    session_id = session_res.json()["id"]

    # Generate 50 unique texts
    texts = [f"Concurrent message secret payload #{i}" for i in range(50)]

    # Async function sending a single message
    async def send_msg(txt):
        return await client.post("/messages", json={
            "session_id": session_id,
            "sender_id": 201,
            "text": txt
        })

    # Spawn 50 concurrent requests
    responses = await asyncio.gather(*(send_msg(t) for t in texts))

    # Assert all messages were written successfully (HTTP 201)
    for res in responses:
        assert res.status_code == 201

    # Fetch messages and verify they decrypted correctly
    history_res = await client.get(f"/sessions/{session_id}/messages?user_id=201")
    assert history_res.status_code == 200
    messages = history_res.json()
    assert len(messages) == 50

    returned_texts = [m["text"] for m in messages]
    for t in texts:
        assert t in returned_texts

