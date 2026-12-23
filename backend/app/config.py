from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from pydantic import field_validator, model_validator
from typing import Annotated


class Settings(BaseSettings):
    # .env may live in backend/ or the repo root
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    app_env: str = "development"
    app_name: str = "FISHUT"
    database_url: str = "sqlite:///./aquarium.db"
    # Real sensors are connected (Dec 2026); true brings back the demo tanks and the simulator.
    simulation_mode: bool = False
    # Farm local time vs UTC (India = 5.5). Only used to put the simulated dawn at local dawn.
    farm_utc_offset_hours: float = 5.5
    device_api_key: str = "dev-device-key-change-me"
    # Phase 6: operators log in (password) instead of a shared operator key;
    # devices still authenticate with the device key.
    operator_password: str = "letmein"
    secret_key: str = "dev-secret-change-me"
    # Retention policy (Phase 6): delete readings older than this many days; 0 = keep all.
    retention_days: int = 0
    # A gateway posts readings every 1–5 min (Phase 3); 10 min of silence is off-line.
    device_offline_minutes: int = 10
    # Disease photo checker (ml/disease_service.py), e.g. http://disease:8100; unset = feature off.
    disease_url: str = ""
    alert_webhook_url: str = ""
    alert_webhook_token: str = ""
    alert_escalation_minutes: int = 5
    push_vapid_private_key: str = ""
    push_vapid_public_key: str = ""
    push_vapid_subject: str = "https://fishut-one.vercel.app/"
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split(cls, v):
        return [o.strip() for o in v.split(",") if o.strip()] if isinstance(v, str) else v

    @model_validator(mode="after")
    def validate_production(self):
        if self.app_env.lower() == "production":
            if (self.device_api_key == "dev-device-key-change-me" or len(self.device_api_key) < 24
                    or self.secret_key == "dev-secret-change-me" or len(self.secret_key) < 32
                    or self.operator_password == "letmein" or len(self.operator_password) < 12):
                raise ValueError("Production requires unique strong DEVICE_API_KEY, SECRET_KEY and OPERATOR_PASSWORD")
            if self.simulation_mode:
                raise ValueError("Production cannot use simulation data")
            if self.alert_webhook_url and not self.alert_webhook_url.startswith("https://"):
                raise ValueError("Production alert webhook must use HTTPS")
        if self.alert_escalation_minutes < 1:
            raise ValueError("ALERT_ESCALATION_MINUTES must be positive")
        return self


settings = Settings()
