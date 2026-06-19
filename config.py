"""
Конфигурация сервиса. Все настройки читаются из переменных окружения (.env).
"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    github_token: str = ""
    github_api_url: str = "https://api.github.com"
    github_codeload_url: str = "https://codeload.github.com"

    # CORS
    cors_allow_origins: list[str] = ["*"]

    openrouter_api_key: str = ""
    openrouter_api_url: str = "https://openrouter.ai/api/v1/chat/completions"
    openrouter_model: str = "nvidia/nemotron-3-super-120b-a12b:free"


settings = Settings()
