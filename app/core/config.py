from typing import List, Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    PROJECT_NAME: str = "CyclePay Backend"
    VERSION: str = "0.1.0"
    API_V1_PREFIX: str = "/api/v1"
    DEBUG: bool = True
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    # /docs, /redoc y /openapi.json: activar solo en desarrollo
    ENABLE_DOCS: bool = False

    # CORS
    CORS_ORIGINS: List[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
    ]

    #AI Settings
    AI_BASE_URL: str = "http://192.168.0.148:11434/v1"
    AI_MODEL: str = "Qwen2.5-VL-3B-Instruct-4bit"
    AI_TIMEOUT_SECONDS: float = 60.0
    AI_APIKEY: Optional[str] = None
    AI_CONNECT_TIMEOUT_SECONDS: float = 3.0
    AI_MAX_TOKENS: int = 512
    # Con entradas mayores, Qwen2.5-VL-3B-4bit devolvió respuestas vacías en las pruebas.
    AI_IMAGE_MAX_PIXELS: int = 1_000_000
    AI_QUEUE_WAIT_SECONDS: float = 5.0
    AI_RATE_LIMIT_PER_MINUTE: int = 5

    # Firebase Auth: proyecto cuyos ID tokens se aceptan
    FIREBASE_PROJECT_ID: Optional[str] = None

    # Imágenes de comprobantes
    MAX_IMAGE_SIZE_MB: int = 10
    IMAGE_MAX_PIXELS: int = 25_000_000


settings = Settings()
