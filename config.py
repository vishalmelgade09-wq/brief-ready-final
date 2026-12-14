from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ai_provider: str = "auto"  # "auto" (gemini if a key is set, else mock), "gemini" or "mock"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-flash-latest"
    gemini_model_fallbacks: str = "gemini-2.5-flash,gemini-3.6-flash,gemini-3.5-flash"
    frontend_dir: str = ""  # default: ../frontend next to backend/
    ai_timeout_seconds: float = 30.0
    min_input_chars: int = 10
    max_input_chars: int = 3000
    allowed_origins: str = ("http://localhost:5173,http://127.0.0.1:5173,"
                            "http://localhost:3000,http://127.0.0.1:3000,http://localhost:8080,http://127.0.0.1:8080")
    rate_limit_requests: int = 10
    rate_limit_window_seconds: int = 60
    verify_rate_limit_requests: int = 60
    log_level: str = "INFO"

    @property
    def fallback_models(self) -> list[str]:
        return [m.strip() for m in self.gemini_model_fallbacks.split(",") if m.strip()]

    @property
    def origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
