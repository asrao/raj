from pathlib import Path

from pydantic import Field, SecretStr

from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_DIR = Path(__file__).resolve().parent


class Settings(BaseSettings):
    brand_name: str = Field(default="MCQ Challenge", min_length=1)
    brand_name_sug: str = Field(default="MCQ Challenge", min_length=1)
    registration_terms: list[str] = Field(
        default_factory=lambda: [
            'Each subject test has 20 questions and a 15-minute time limit.',
            'You can take one subject at a time. Once you submit a subject, you cannot retake it.',
            'To qualify for a rank, score at least 50% in each of at least three different subjects.',
        ],
        min_length=1,
    )
    admin_username: str = "admin"
    admin_password: SecretStr | None = None
    sqlite_database_file: Path = PROJECT_DIR / "geetanjal.sqlite3"
    
    registrations_sheet_name: str = "Registrations"
    questions_sheet_name: str = "Questions"
    submissions_sheet_name: str = "TestSubmissions"

    model_config = SettingsConfigDict(env_file=PROJECT_DIR / ".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()
