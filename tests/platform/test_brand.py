import json
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr, ValidationError

import android_build
from haatly.identity.app.recovery import already_registered, reset_message, verification
from haatly.main import create_app
from haatly.platform.public import Settings

BRAND = "Loom & Co"


def settings(**overrides: object) -> Settings:
    secrets = {"db_owner_password": SecretStr("x"), "db_app_password": SecretStr("x")}
    return Settings.model_validate(secrets | overrides)


def test_the_brand_defaults_and_refuses_line_breaks() -> None:
    assert settings(brand_name="  ").brand_name == "Vastra Vibe"
    assert settings(brand_name=BRAND, operator_name="").operator_name == "the Loom & Co team"
    with pytest.raises(ValidationError, match="HAATLY_BRAND_NAME"):
        settings(brand_name="Loom\nBcc: x")


@pytest.mark.anyio
async def test_one_setting_renames_every_page() -> None:
    app = create_app(settings(brand_name=BRAND, operator_name=""))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://localhost:8443") as client:
        manifest = (await client.get("/manifest.webmanifest")).json()
        assert (manifest["name"], manifest["short_name"]) == (BRAND, BRAND)
        for path in ("/login", "/privacy", "/terms", "/offline", "/c/shoes"):
            text = (await client.get(path, headers={"Accept": "text/html"})).text
            assert "Loom &amp; Co</title>" in text
            assert "loom &amp; co</p>" in text
            assert "vastra" not in text.lower()
        refused = await client.post("/login", headers={"Accept": "text/html"})
        assert refused.status_code == 403
        assert "Open Loom &amp; Co at its own address" in refused.text
    assert app.title == BRAND


def test_emails_carry_the_brand() -> None:
    for message in (
        verification("a@b.test", "https://x.test", "t", BRAND),
        already_registered("a@b.test", "https://x.test", BRAND),
        reset_message("a@b.test", "https://x.test", "t", BRAND),
    ):
        assert BRAND in message.subject
        assert BRAND in message.body


def test_the_android_app_takes_the_brand(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(android_build, "PROJECT", tmp_path)
    for value, expected in (("", "Vastra Vibe"), (BRAND, BRAND)):
        monkeypatch.setenv("HAATLY_BRAND_NAME", value)
        android_build.render_manifest("x.test", {"path": "k", "alias": "a"})
        manifest = json.loads((tmp_path / "twa-manifest.json").read_text(encoding="utf-8"))
        assert (manifest["name"], manifest["launcherName"]) == (expected, expected)
