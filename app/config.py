"""Application configuration loaded from environment variables."""

import os


def _normalize_database_url(url: str) -> str:
    """Normalize legacy postgres:// URLs for SQLAlchemy compatibility."""
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql://", 1)
    return url


class Config:
    """Default configuration backed by environment variables."""

    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-insecure-secret-key-change-me")
    PASSPORT_SIGNING_KEY = os.environ.get(
        "PASSPORT_SIGNING_KEY", "dev-insecure-passport-key-change-me"
    )

    SQLALCHEMY_DATABASE_URI = _normalize_database_url(
        os.environ.get("DATABASE_URL") or "sqlite:///skillproof.db"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    REDIS_URL = os.environ.get("REDIS_URL", "")
    CELERY_BROKER_URL = (
        os.environ.get("CELERY_BROKER_URL") or REDIS_URL or "memory://"
    )
    CELERY_RESULT_BACKEND = (
        os.environ.get("CELERY_RESULT_BACKEND") or REDIS_URL or "cache+memory://"
    )
    RATELIMIT_STORAGE_URI = (
        os.environ.get("RATELIMIT_STORAGE_URI") or REDIS_URL or "memory://"
    )

    GITHUB_CLIENT_ID = os.environ.get("GITHUB_CLIENT_ID", "")
    GITHUB_CLIENT_SECRET = os.environ.get("GITHUB_CLIENT_SECRET", "")
    LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
    LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "")
    LLM_MODEL = os.environ.get("LLM_MODEL", "")
    STORAGE_BUCKET = os.environ.get("STORAGE_BUCKET", "")

    MAX_CONTENT_LENGTH = 5 * 1024 * 1024  # 5 MB upload cap
    WEBCAM_RETENTION_SECONDS = int(os.environ.get("WEBCAM_RETENTION_SECONDS", "300"))
    SIGNED_URL_MAX_AGE_SECONDS = int(
        os.environ.get("SIGNED_URL_MAX_AGE_SECONDS", "900")
    )

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    WTF_CSRF_ENABLED = True


class ProductionConfig(Config):
    """Hardened configuration for deployed production environments."""

    SESSION_COOKIE_SECURE = (
        os.environ.get("SESSION_COOKIE_SECURE", "true").lower() == "true"
    )
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE
    PREFERRED_URL_SCHEME = "https"

    @classmethod
    def validate(cls):
        """Ensure production secrets are not left on insecure dev placeholders."""
        insecure_defaults = {
            "dev-insecure-secret-key-change-me",
            "dev-insecure-passport-key-change-me",
            "change-me-in-production",
            "",
        }
        if cls.SECRET_KEY in insecure_defaults:
            raise RuntimeError("SECRET_KEY must be set to a strong secret in production.")
        if cls.PASSPORT_SIGNING_KEY in insecure_defaults:
            raise RuntimeError(
                "PASSPORT_SIGNING_KEY must be set to a strong secret in production."
            )


class TestingConfig(Config):
    """Configuration used during automated test runs."""

    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    RATELIMIT_STORAGE_URI = "memory://"
    CELERY_BROKER_URL = "memory://"
    CELERY_RESULT_BACKEND = "cache+memory://"
    LLM_API_KEY = ""
    WTF_CSRF_ENABLED = False
