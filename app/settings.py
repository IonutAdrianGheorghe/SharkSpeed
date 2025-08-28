from pydantic_settings import BaseSettings        # v2 location
from pydantic import AnyHttpUrl                   # still from pydantic

class Settings(BaseSettings):
    # optional but nice: load .env if present; ignore unknown vars
    model_config = {"env_file": ".env", "extra": "ignore"}

    APP_NAME: str = "TinyURL+"
    BASE_URL: AnyHttpUrl = "http://localhost:8000"
    DATABASE_URL: str = "sqlite+aiosqlite:///./tinyurl.db"

settings = Settings()
