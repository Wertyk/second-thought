"""Keep test settings independent of developer and deployment configuration."""

import os
from pathlib import Path

import pytest
from pydantic import AliasChoices

from second_thought.bootstrap import _RuntimeSettings
from second_thought.infrastructure.config import Settings


@pytest.fixture(autouse=True)
def isolate_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    names = {"second_thought_demo"}
    for name, field in _RuntimeSettings.model_fields.items():
        names.add(name.casefold())
        alias = field.validation_alias
        if isinstance(alias, str):
            names.add(alias.casefold())
        elif isinstance(alias, AliasChoices):
            names.update(choice.casefold() for choice in alias.choices if isinstance(choice, str))
    for key in tuple(os.environ):
        if key.casefold() in names:
            monkeypatch.delenv(key)
    for model in (Settings, _RuntimeSettings):
        monkeypatch.setattr(model, "model_config", model.model_config | {"env_file": None})


@pytest.fixture
def test_dotenv(isolate_settings: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for model in (Settings, _RuntimeSettings):
        monkeypatch.setattr(
            model, "model_config", model.model_config | {"env_file": tmp_path / ".env"}
        )
