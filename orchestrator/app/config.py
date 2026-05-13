from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    postgres_url: str = Field(default="", validation_alias="POSTGRES_URL")
    redis_url: str = Field(default="", validation_alias="REDIS_URL")
    qdrant_url: str = Field(default="", validation_alias="QDRANT_URL")


settings = Settings()
