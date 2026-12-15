from enum import StrEnum
from ipaddress import ip_network
from typing import Annotated, Self

from pydantic import AfterValidator, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_PRODUCTION_SECRET_LENGTH = 24
DEFAULT_BRAND_NAME = "Vastra Vibe"


def clean_brand_name(value: str) -> str:
    name = value.strip() or DEFAULT_BRAND_NAME
    if not name.isprintable():
        raise ValueError("HAATLY_BRAND_NAME must be one line of printable text")
    return name


BrandName = Annotated[str, AfterValidator(clean_brand_name)]


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"

    @property
    def production_like(self) -> bool:
        return self in {Environment.STAGING, Environment.PRODUCTION}


class StoreApproval(StrEnum):
    AUTO = "auto"
    MANUAL = "manual"


class InsecureProductionSettingsError(ValueError):
    pass


class InvalidTrustedProxyError(ValueError):
    pass


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="HAATLY_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    environment: Environment = Environment.DEVELOPMENT
    db_host: str = "127.0.0.1"
    db_port: int = 55432
    db_name: str = "haatly"
    db_owner_password: SecretStr
    db_app_password: SecretStr
    db_ops_password: SecretStr | None = None
    public_origin: str = "https://localhost:8443"
    worker_idle_seconds: float = 5.0
    trusted_proxies: str = ""
    feature_checkout: bool = False
    store_approval: StoreApproval = StoreApproval.AUTO
    support_email: str = "support@localhost"
    brand_name: BrandName = DEFAULT_BRAND_NAME
    operator_name: str = ""

    @model_validator(mode="after")
    def name_the_operator(self) -> Self:
        self.operator_name = self.operator_name.strip() or f"the {self.brand_name} team"
        return self

    @property
    def trusted_proxy_list(self) -> list[str]:
        return [entry.strip() for entry in self.trusted_proxies.split(",") if entry.strip()]

    @model_validator(mode="after")
    def check_trusted_proxies(self) -> Self:
        for entry in self.trusted_proxy_list:
            try:
                ip_network(entry, strict=False)
            except ValueError as error:
                raise InvalidTrustedProxyError(f"not an IP address or network: {entry}") from error
        return self

    @model_validator(mode="after")
    def refuse_weak_production_secrets(self) -> Self:
        if not self.environment.production_like:
            return self
        for secret in (self.db_owner_password, self.db_app_password):
            if len(secret.get_secret_value()) < MIN_PRODUCTION_SECRET_LENGTH:
                raise InsecureProductionSettingsError("production secrets are too short")
        if not self.public_origin.startswith("https://"):
            raise InsecureProductionSettingsError("production origin must be https")
        if not self.trusted_proxy_list:
            raise InsecureProductionSettingsError("production needs HAATLY_TRUSTED_PROXIES")
        if "@" not in self.support_email or self.support_email.endswith("@localhost"):
            raise InsecureProductionSettingsError("production needs HAATLY_SUPPORT_EMAIL")
        return self
