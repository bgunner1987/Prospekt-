"""Tests der Home-Assistant-Integration mit echtem Home Assistant (pytest-homeassistant).

Aufruf: pytest tests_ha   (in einer Umgebung mit pytest-homeassistant und ical)"""
import pytest


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir):
    """Eigener Ordner je Test: die lokalen To-do-Listen schreiben echte Dateien."""
    return hass_tmp_config_dir


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def zwischenordner_im_test(tmp_path, monkeypatch):
    """Der Ordner des Rechenprozesses liegt sonst unter /tmp und bliebe nach dem Test liegen."""
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))


@pytest.fixture(autouse=True)
def deutsch(hass):
    """Entitätsnamen (und damit die Entitäts-IDs) auf Deutsch, wie in der Doku."""
    hass.config.language = "de"
