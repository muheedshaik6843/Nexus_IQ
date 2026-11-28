from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file="../.env", extra="ignore")
    app_env: str = "local"
    jwt_secret: str
    access_token_minutes: int = 30
    database_url: str = "sqlite:///./nexusiq.db"
    local_services: bool = True
    local_data_dir: str = "./.data"
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str | None = None
    qdrant_collection: str = "nexusiq_chunks_v1"
    s3_endpoint_url: str | None = None
    s3_bucket: str = "nexusiq"
    s3_access_key: str | None = None
    s3_secret_key: str | None = None
    s3_region: str = "us-east-1"
    max_upload_mb: int = 20
    hf_token: str | None = None
    hf_chat_model: str = "Qwen/Qwen2.5-7B-Instruct"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    nvidia_api_key: str | None = None
    nvidia_model: str = "nvidia/nemotron-3.5-bolt-e4b"
    hf_embed_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    llm_mode: str = "mock"
    frontend_origins: str = "http://localhost:5173"
    log_level: str = "INFO"

settings = Settings()
