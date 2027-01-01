"""
PredictIQ Backend Configuration
Loads environment variables via pydantic-settings.
"""
import os
import warnings
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Neon PostgreSQL
    DATABASE_URL: str
    # Explicit release contract. Manual planning never claims ML availability.
    RELEASE_MODE: Literal["prediction", "manual_budget"] = "prediction"
    DB_POOL_MIN_SIZE: int = 2
    DB_POOL_MAX_SIZE: int = 10
    DB_COMMAND_TIMEOUT: int = 30

    # Firebase — provide EITHER a file path OR raw JSON string
    FIREBASE_CREDENTIALS_PATH: str = "./firebase-service-account.json"
    FIREBASE_CREDENTIALS_JSON: str = ""  # Raw JSON string (for Codespaces/Railway)

    # CORS
    ALLOWED_ORIGINS: str = "http://localhost:5173,http://localhost:3000"

    # ML Production Artifacts Directory (optional override, defaults to backend/ml/artifacts/production_v2)
    ML_ARTIFACTS_DIR: str = ""

    # Application
    DEFAULT_HOURLY_RATE_USD: float = 75.0
    APP_ENV: str = "development"
    APP_VERSION: str = "2.0.0-rc.3"

    # Object Storage (S3 / local filesystem)
    STORAGE_BACKEND: Literal["local", "s3"] = "local"
    ALLOW_LOCAL_STORAGE_IN_PRODUCTION: bool = False
    S3_BUCKET_NAME: str = "predictiq-documents"
    S3_REGION: str = "us-east-1"
    S3_ACCESS_KEY_ID: str = ""
    S3_SECRET_ACCESS_KEY: str = ""
    S3_ENDPOINT_URL: str = ""  # For S3-compatible services (MinIO, R2)
    LOCAL_STORAGE_PATH: str = "./uploads"  # Local dev storage

    @model_validator(mode="after")
    def _validate_secrets(self) -> "Settings":
        """Crash fast if critical secrets are still placeholder values."""
        if os.environ.get("FIREBASE_AUTH_EMULATOR_HOST") and self.APP_ENV not in ("test", "testing", "ci"):
            raise ValueError("Firebase Auth emulator is only permitted in isolated test environments")
        if (self.APP_ENV.lower() in ("prod", "production", "staging")
                and self.STORAGE_BACKEND == "local" and not self.ALLOW_LOCAL_STORAGE_IN_PRODUCTION):
            raise ValueError("Production requires S3 storage or explicit durable local storage opt-in")
        if self.STORAGE_BACKEND == "s3":
            if not self.S3_BUCKET_NAME.strip():
                raise ValueError("S3_BUCKET_NAME is required")
            if bool(self.S3_ACCESS_KEY_ID) != bool(self.S3_SECRET_ACCESS_KEY):
                raise ValueError("Provide both S3 credentials or use the provider credential chain")
        if self.APP_ENV not in ("test", "testing", "ci") and (not self.DATABASE_URL or "your-" in self.DATABASE_URL):
            warnings.warn(
                "DATABASE_URL is a placeholder — set a real Neon connection string in .env",
                stacklevel=2,
            )
        return self

    @property
    def cors_origins(self) -> list[str]:
        origins = [origin.strip() for origin in self.ALLOWED_ORIGINS.split(",") if origin.strip()]
        if self.APP_ENV.lower() not in ("prod", "production"):
            # Automatically permit dev/preview frontend ports 5173 through 5179
            for port in range(5173, 5180):
                for host in ("localhost", "127.0.0.1"):
                    origin = f"http://{host}:{port}"
                    if origin not in origins:
                        origins.append(origin)
        return origins


settings = Settings()
