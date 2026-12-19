"""Tests for centralized pydantic-settings configuration."""

from app.core.config import Settings


def test_default_settings_are_safe() -> None:
    settings = Settings(_env_file=None)
    assert settings.app_name == "ProofLoop"
    assert settings.app_version == "0.1.0"
    assert settings.app_env == "development"
    assert settings.debug is False
    assert settings.api_v1_prefix == "/api/v1"
    assert settings.get_database_url() is None


def test_blank_database_url_treated_as_unconfigured() -> None:
    settings = Settings(_env_file=None, database_url="   ")
    assert settings.database_url is None
    assert settings.get_database_url() is None


def test_database_url_is_masked_in_repr_and_str() -> None:
    secret_url = "postgresql+psycopg://admin:super_secret_pw@127.0.0.1:5432/proofloop"
    settings = Settings(_env_file=None, database_url=secret_url)

    assert settings.get_database_url() == secret_url
    assert "super_secret_pw" not in repr(settings)
    assert "super_secret_pw" not in str(settings)


def test_api_v1_prefix_is_normalized() -> None:
    settings = Settings(_env_file=None, api_v1_prefix="api/v1/")
    assert settings.api_v1_prefix == "/api/v1"
