"""Tests der Home-Assistant-Integration mit echtem Home Assistant (pytest-homeassistant-custom-component).

Aufruf: pytest tests_ha   (in einer Umgebung mit pytest-homeassistant-custom-component und ical)"""
import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield
