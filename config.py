import os
from datetime import timedelta
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


def _normalize_database_url(url: str | None) -> str:
    if not url:
        instance_dir = os.path.join(BASE_DIR, "instance")
        os.makedirs(instance_dir, exist_ok=True)
        return f"sqlite:///{os.path.join(instance_dir, 'mobility_assistant.db').replace(os.sep, '/')}"
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql://", 1)
    return url


class Config:
    """Base configuration compatible with SQLite (local) and PostgreSQL (production)."""

    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-mobility-assistant-calleton-change-me")
    SQLALCHEMY_DATABASE_URI = _normalize_database_url(os.environ.get("DATABASE_URL"))
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    WTF_CSRF_ENABLED = True
    REMEMBER_COOKIE_DURATION = timedelta(days=14)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"

    # Default clinical-guidance reference thresholds (user-configurable per patient)
    DEFAULT_THRESHOLDS = {
        "heart_rate_min": 50,
        "heart_rate_max": 110,
        "systolic_max": 140,
        "systolic_min": 90,
        "diastolic_max": 90,
        "diastolic_min": 60,
        "spo2_min": 92,
        "temp_c_min": 35.5,
        "temp_c_max": 38.0,
        "glucose_fasting_max": 126,
        "glucose_fasting_min": 70,
        "glucose_post_meal_max": 180,
        "battery_low_pct": 20,
        "sedentary_minutes_max": 90,
    }

    ESP32_MAX_CLOCK_SKEW_SECONDS = int(os.environ.get("ESP32_MAX_CLOCK_SKEW_SECONDS", "86400"))


class DevelopmentConfig(Config):
    DEBUG = True


class TestingConfig(Config):
    TESTING = True
    WTF_CSRF_ENABLED = False
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"


class ProductionConfig(Config):
    DEBUG = False
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"


config_by_name = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}
