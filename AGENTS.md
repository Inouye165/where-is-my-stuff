# AGENTS.md - Engineering Guidelines for Autonomous & Human Contributors

## 1. Project Philosophy & Tone
This codebase is maintained with direct, pragmatic human engineering standards.
- **No AI Filler**: Avoid vacuous comments (`# Initialize variables`, `# Returns the result`), over-engineered boilerplate, and speculative abstractions.
- **Zero Hallucinated / Made-Up Information**:
  - Autonomous agents must **NEVER** fabricate, assume, or invent physical spaces, room names, item attributes, quantities, part numbers, or seed data.
  - Do **NOT** assume the user has a "Basement", "Garage", "Workshop", "Main House", or "Shed" unless explicitly provided by the user.
  - If information (e.g., location, room, quantity, category, specs) is missing or unconfirmed, use `None` or an explicit placeholder such as `"Unknown"` / `"Unknown Location"`.
  - Never populate live user databases with fabricated "sample" assets unless explicitly requested by the user for testing purposes.
- **Code Clarity**: Write self-documenting code with precise names, explicit type hints, and standard idioms.
- **Single Source of Truth**: Keep data models, schemas, and database constraints synchronized without duplicate validation logic.

---

## 2. Technology Stack & Boundaries
- **Runtime**: Python 3.11+
- **Framework**: FastAPI (async REST API + static UI mounting)
- **Validation & Serialization**: Pydantic v2
- **ORM / Persistence**: SQLAlchemy 2.0 (`Mapped[]` / `mapped_column()` declarative models)
- **Database Engine**: SQLite with `PRAGMA foreign_keys = ON;`, `PRAGMA journal_mode = WAL;`, `PRAGMA synchronous = NORMAL;`, and `PRAGMA busy_timeout = 5000;`. Must remain fully compatible with PostgreSQL.
- **Testing**: `pytest`, `httpx` (async test client), `pytest-asyncio`
- **Image, Document & Media Processing**: `Pillow` (resizing, EXIF orientation, WebP thumbnails), `opencv-python-headless`, `rapidocr-onnxruntime`, `reportlab`, `pypdf`, `qrcode[pil]`, `cryptography` (local LAN TLS)

---

## 3. Directory Structure
```
d:\inventory\
├── app\
│   ├── api\               # 9 versioned FastAPI routers (/api/v1/...)
│   │   ├── auth.py
│   │   ├── documents.py
│   │   ├── items.py
│   │   ├── label_scan.py
│   │   ├── locations.py
│   │   ├── photos.py
│   │   ├── search.py
│   │   ├── system.py
│   │   └── unit_setup.py
│   ├── core\              # App config, DB, middleware, auth, rate limits, TLS (9 modules)
│   │   ├── config.py
│   │   ├── database.py
│   │   ├── exceptions.py
│   │   ├── logging_config.py
│   │   ├── middleware.py
│   │   ├── network.py
│   │   ├── rate_limit.py
│   │   ├── security.py
│   │   └── tls.py
│   ├── db\                # Schema migrations & online SQLite backups
│   │   ├── backup.py
│   │   └── migrations.py
│   ├── models\            # SQLAlchemy 2.0 ORM models (4 files)
│   │   ├── audit.py
│   │   ├── item.py
│   │   ├── location.py
│   │   └── session.py
│   ├── repositories\      # Parameterized SQLAlchemy data access
│   │   ├── item_repository.py
│   │   └── location_repository.py
│   ├── schemas\           # Pydantic v2 request/response models (10 files)
│   ├── services\          # Business logic, vision, OCR, PDF, auth & storage
│   ├── static\            # Zero-build ES module SPA & mobile handoff pages
│   │   ├── css\           # app.css, unit-setup.css
│   │   ├── icons\
│   │   ├── js\            # 37 ES modules
│   │   ├── index.html
│   │   ├── capture.html
│   │   ├── setup.html
│   │   ├── label-capture.html
│   │   ├── manifest.webmanifest
│   │   └── sw.js
│   └── main.py            # App factory & ASGI entry point
├── data\                  # Local data storage (ignored by git except .gitkeep)
│   ├── inventory.db
│   ├── backups\
│   ├── certs\
│   └── uploads\
│       ├── originals\
│       ├── thumbnails\
│       └── attachments\
├── logs\                  # Rotating server logs
├── tests\                 # Isolated pytest + Node ESM test suite
│   ├── conftest.py        # Fixtures, test DB session, test client
│   ├── http_mocks.py
│   └── test_*.py
├── .env.example
├── .github\workflows\ci.yml
├── AGENTS.md
├── ARCHITECTURE.md
├── CODE_AUDIT.md
├── README.md
├── SECURITY_PUBLIC_LAUNCH.md
├── TODO.md
├── VISION.md
├── inventory.ps1          # Windows PowerShell foreground launcher
├── pyproject.toml
├── pytest.ini
├── requirements.lock
├── requirements.txt
├── restore_backup.py
└── run.py                 # HTTP/optional HTTPS runner (127.0.0.1 behind Tailscale or 0.0.0.0 for LAN)
```

---

## 4. Development & Testing Protocol (Strict TDD)

### The TDD Workflow
1. **Red**: Before implementing any endpoint or business service, write the failing test in `tests/`.
2. **Green**: Write the minimal code necessary in `app/` to pass the test.
3. **Refactor**: Clean up implementation without altering external contracts or breaking tests.
4. **Regression**: Any reported bug must be reproduced with an isolated test in `tests/test_regression.py` before applying the fix.

### Running Tests
```bash
pytest -v
```
All tests must execute against an isolated in-memory or temporary test SQLite database with foreign keys enabled. Tests must never write to `data/inventory.db`.

---

## 5. Coding Standards & Invariants

### 1. Database Transactions & Integrity
- Foreign keys must always be enforced:
  ```python
  @event.listens_for(Engine, "connect")
  def set_sqlite_pragma(dbapi_connection, connection_record):
      if isinstance(dbapi_connection, sqlite3.Connection):
          cursor = dbapi_connection.cursor()
          cursor.execute("PRAGMA foreign_keys=ON")
          cursor.execute("PRAGMA journal_mode=WAL")
          cursor.execute("PRAGMA synchronous=NORMAL")
          cursor.execute("PRAGMA busy_timeout=5000")
          cursor.close()
  ```
- Use clean dependency-injected synchronous SQLAlchemy session management (`Depends(get_db, scope="function")`) so commits complete before HTTP responses are sent; services call `db.flush()` and leave `commit()`/`rollback()` to the caller.
- Every mutation must commit or rollback cleanly.

### 2. Location Tree Hierarchy
- Locations can be top-level (e.g. `parent_id = None` for Shed, Public Storage, House) or nested arbitrarily deep (`Parent -> Child`).
- A location record must validate that it cannot be set as its own ancestor (prevent circular trees).
- Display paths must be computable as breadcrumbs (e.g. `Public Storage Unit 4B > Shelf 2 > Red Bin #3`).

### 3. Dual Photo Associations
- **Location/Bin Photos**: Attached directly to the Location/Bin.
  - `context_photo`: Wide shot of the area where the bin or shelf sits.
  - `container_photo`: Close-up of the bin, tote, or organizer.
- **Item Photos**: Attached to the Item itself (`item_photo`).
- Uploads must be stored with UUID filenames. Raw files must never overwrite existing assets.

### 4. "Last Seen" / Audit Invariant
- Any item creation, move, or explicit "Verify" action writes an entry to `audit_logs` and updates `item.last_seen_at`.
- Timezones must always be stored in UTC (`datetime.now(timezone.utc)`).

### 5. Network & Binding Invariants
- Use `HOST=127.0.0.1` (with `HTTPS_ENABLED=false`) when fronted by Tailscale Serve or another local TLS reverse proxy; use `HOST=0.0.0.0` only for direct unproxied LAN access.
- Port defaults: `8000` (HTTP) and `8443` (optional companion HTTPS when `HTTPS_ENABLED=true`).

---

## 6. API Guidelines
- Version all endpoints under `/api/v1/...`.
- Return proper HTTP status codes: `201 Created` for creations, `404 Not Found` for missing resources, `422 Unprocessable Entity` for validation errors.
- Support JSON request bodies for metadata and `multipart/form-data` for image uploads.
- Auto-generate complete OpenAPI documentation at `/docs`.

