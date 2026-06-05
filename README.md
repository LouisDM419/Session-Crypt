# SessionCrypt

A production-ready, standalone FastAPI chat microservice demonstrating a secure, hierarchical session-based chat protocol with transparent database-level envelope encryption.

---

## 🔒 Threat Model & Security Architecture

In typical backend databases, messages are either encrypted at rest (which only protects against physical disk theft) or encrypted with a single static key stored in the codebase (which exposes all message history if that key or the DB is compromised).

**SessionCrypt** implements a two-layered hierarchical encryption scheme:

```mermaid
graph TD
    subgraph System Environment
        MK[System Master Key / KEK]
    end
    subgraph Database
        subgraph ChatSession Record
            CS[Session Metadata]
            ESK[Envelope Encrypted Session Key / DEK]
        end
        subgraph Message Records
            EM1[Ciphertext Message 1]
            EM2[Ciphertext Message 2]
        end
    end

    MK -->|Encrypts| ESK
    ESK -->|Decrypted by Master Key| SK[Raw Session Key / DEK]
    SK -->|Encrypts / Decrypts| EM1
    SK -->|Encrypts / Decrypts| EM2
```

1. **System Master Key (Key-Encrypting Key / KEK)**: Stored securely in environment variables (e.g. via KMS or Docker Secrets). Used to derive two distinct Fernet keys deterministically.
2. **Session Key (Data Encryption Key / DEK)**: Generated uniquely per `ChatSession` (a Fernet key). It is double-pass encrypted using the KEK before storing in the database.
3. **Message Encryption**: Every message text is encrypted using the decrypted session key (DEK) of its corresponding `ChatSession`.
4. **Transparent ORM Interception**: Interceptors (SQLAlchemy event listeners) capture reads/writes on `EncryptedMessage` and transparently handle encryption/decryption at the database barrier. Database administrators querying the SQL database directly only see encrypted session keys and ciphertext messages.

---

## 🛠️ Tech Stack

- **Core**: FastAPI (Python 3.10+), Uvicorn, Pydantic v2
- **ORM / Persistence**: SQLAlchemy 2.0 (Async), asyncpg, SQLite (aiosqlite) / PostgreSQL
- **Security**: Cryptography (Fernet)
- **Dependency Management**: uv
- **Testing**: Pytest, Pytest-Asyncio, HTTPX

---

## 🚀 Getting Started

### Prerequisites

- Docker and Docker Compose
- Python 3.10+ (if running locally without Docker)
- [uv](https://github.com/astral-sh/uv) (for package management)

### Local Installation & Sync

1. Clone and navigate to the directory:
   ```bash
   cd /home/louis/SessionCrypt
   ```
2. Copy environment variables:
   ```bash
   cp .env.example .env
   ```
3. Sync dependencies:
   ```bash
   uv sync
   ```

### 🧪 Running Tests

We have written an asynchronous Pytest suite to verify the security flow and concurrency under load (spawning 50 concurrent writes):

```bash
PYTHONPATH=. uv run pytest -v
```

---

## 🐳 Running with Docker

You can spin up the full production environment (FastAPI web app + PostgreSQL container) using Docker Compose:

1. Build and run:
   ```bash
   docker compose up --build -d
   ```
2. Inspect logs:
   ```bash
   docker compose logs -f
   ```
3. Test endpoints:
   - Healthcheck: `GET http://localhost:8000/health`
   - API Docs: `GET http://localhost:8000/docs` (Swagger UI)

---

## 🔬 Database Inspection

Verify that the database stores only ciphertext.

1. Connect to PostgreSQL container:
   ```bash
   docker compose exec db psql -U postgres -d sessioncrypt
   ```
2. Query message rows:
   ```sql
   SELECT text FROM messages;
   ```
   *Output shows only encrypted strings:*
   ```text
   gAAAAABqIdgh6lTwO3zcPanv7QR0ZbIcfCROMm5nHSXJZPGOM...
   ```
