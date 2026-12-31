from pathlib import Path
import os

from app.core.isolation import prepare_isolated_environment

_ISOLATED_ENV = prepare_isolated_environment(prefix="wims_pytest_")
_SESSION_TEMP_DIR = _ISOLATED_ENV.root

from fastapi.testclient import TestClient  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import create_engine, event, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.core.rate_limit import rate_limiter  # noqa: E402
from app.db.migrations import run_migrations  # noqa: E402
from app.services.auth_session_service import bind_auth_engine, reset_revocation_cache  # noqa: E402
import app.main as main_module  # noqa: E402
from app.main import app  # noqa: E402

TEST_DATABASE_URL = "sqlite:///:memory:"
test_engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


@event.listens_for(test_engine, "connect")
def set_test_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


main_module.engine = test_engine
bind_auth_engine(test_engine)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


@pytest.fixture(scope="session", autouse=True)
def setup_test_directories():
    for env_key in (
        "PUBLIC_BASE_URL",
        "CORS_ALLOWED_ORIGINS",
        "ALLOWED_HOSTS",
        "WIMS_AUTH_MODE",
        "ALLOW_SELF_REGISTRATION",
        "WIMS_ACCESS_PIN",
        "WIMS_AUTH_BYPASS_LOCALHOST",
        "WIMS_SESSION_SECRET",
        "TRUST_LOCAL_PROXY_HEADERS",
        "SCANNER_ENABLED",
        "ALLOW_LOCAL_OLLAMA",
        "MAX_TOTAL_UPLOADS_MB",
        "VISION_PROVIDER",
    ):
        os.environ.pop(env_key, None)
    root = _ISOLATED_ENV.root
    settings.DATA_DIR = _ISOLATED_ENV.data_dir
    settings.UPLOAD_DIR = _ISOLATED_ENV.upload_dir
    settings.ORIGINALS_DIR = _ISOLATED_ENV.originals_dir
    settings.THUMBNAILS_DIR = _ISOLATED_ENV.thumbnails_dir
    settings.ATTACHMENTS_DIR = _ISOLATED_ENV.attachments_dir
    settings.BACKUP_DIR = _ISOLATED_ENV.backup_dir
    settings.CERTS_DIR = _ISOLATED_ENV.certs_dir
    settings.LOG_DIR = _ISOLATED_ENV.log_dir
    settings.ALLOWED_HOSTS = ["testserver"]
    settings.CORS_ALLOWED_ORIGINS = []
    settings.PUBLIC_BASE_URL = None
    settings.WIMS_AUTH_MODE = "pin"
    settings.ALLOW_SELF_REGISTRATION = False
    settings.WIMS_ACCESS_PIN = None
    settings.WIMS_AUTH_BYPASS_LOCALHOST = False
    settings.WIMS_SESSION_SECRET = None
    settings.TRUST_LOCAL_PROXY_HEADERS = True
    settings.SCANNER_ENABLED = True
    settings.ALLOW_LOCAL_OLLAMA = True
    settings.MAX_TOTAL_UPLOADS_MB = 0
    settings.RATE_LIMIT_ENABLED = True
    settings.init_directories()
    from app.core.logging_config import configure_logging
    configure_logging()
    yield
    import logging
    from logging.handlers import RotatingFileHandler
    wims_logger = logging.getLogger("wims")
    for handler in list(wims_logger.handlers):
        if isinstance(handler, RotatingFileHandler):
            wims_logger.removeHandler(handler)
            handler.close()
    _ISOLATED_ENV.cleanup()


@pytest.fixture()
def db_session():
    rate_limiter.reset()
    reset_revocation_cache()
    run_migrations(test_engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        rate_limiter.reset()
        reset_revocation_cache()
        session.close()
        with test_engine.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS schema_migrations"))
        Base.metadata.drop_all(bind=test_engine)


@pytest.fixture()
def client(db_session):
    def override_get_db():
        try:
            yield db_session
            db_session.commit()
        except Exception:
            db_session.rollback()
            raise

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
