from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]

class Settings(BaseSettings):
    ai_provider: str = "gemini"
    ai_model: str = "gemini-3.5-flash-lite"
    conversation_model: str = "gemini-3.5-flash-lite"
    planner_model: str = "gemini-3.6-flash"
    planner_fallback_model: str = "gemini-3.5-flash"
    planner_emergency_model: str = "gemini-3.1-flash-lite"
    planning_max_attempts: int = 3
    embedding_model: str = "gemini-embedding-2"
    gemini_api_key: str = ""
    database_path: str = "data/cad_assistant.db"
    artifact_dir: str = "data/artifacts"
    model_config = SettingsConfigDict(env_file=ROOT_DIR / ".env", extra="ignore")

    def prepare(self) -> None:
        if not Path(self.database_path).is_absolute():
            self.database_path = str(ROOT_DIR / self.database_path)
        if not Path(self.artifact_dir).is_absolute():
            self.artifact_dir = str(ROOT_DIR / self.artifact_dir)
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        Path(self.artifact_dir).mkdir(parents=True, exist_ok=True)


settings = Settings()
