from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    github_token: str = ""
    github_api_url: str = "https://api.github.com"

    # CORS
    cors_allow_origins: list[str] = ["*"]


settings = Settings()
