import os
import logging
from pydantic_settings import BaseSettings, SettingsConfigDict
from cryptography.fernet import Fernet

logger = logging.getLogger(__name__)

class Settings(BaseSettings):
    """
    App-wide settings module leveraging Pydantic v2 BaseSettings.
    Automatically reads variables from the shell environment or a .env file.
    """
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )
    
    # Database URL defaults to an asynchronous SQLite connection (aiosqlite)
    # to facilitate zero-dependency local testing.
    DATABASE_URL: str = "sqlite+aiosqlite:///./sessioncrypt.db"
    
    # System master key used for the outer layer of envelope encryption (Fernet key).
    SYSTEM_MASTER_KEY: str = ""

    def model_post_init(self, __context) -> None:
        """
        Post-initialization hook to ensure a valid system master key is present.
        If empty, a transient key is generated for development safety.
        """
        if not self.SYSTEM_MASTER_KEY:
            transient_key = Fernet.generate_key().decode()
            self.SYSTEM_MASTER_KEY = transient_key
            logger.warning(
                "SYSTEM_MASTER_KEY was empty! A transient master key has been generated "
                "for security. This key will change across restarts, resulting in data loss "
                "for previously encrypted session keys."
            )

settings = Settings()
