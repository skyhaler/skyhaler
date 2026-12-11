from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_NAME: str = "skyhaler"
    APP_ENV: str = "development"
    API_V1_PREFIX: str = "/api/v1"
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = ""
    TWILIO_ACCOUNT_SID: str = ""
    TWILIO_AUTH_TOKEN: str = ""
    TWILIO_FROM: str = ""
    # Cache for /risk and /risk/no2 responses. 0 seconds (or 0 MB) disables it.
    RESPONSE_CACHE_TTL_SECONDS: int = 600
    RESPONSE_CACHE_MAX_MB: int = 256
    DATABASE_URL: str = "postgresql+psycopg2://skyhaler:skyhaler@localhost:5432/skyhaler"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


settings = Settings()
