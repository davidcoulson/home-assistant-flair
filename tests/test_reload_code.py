"""flair.reload_code is wired to the shared hot_reload helper (its own tests live in ha-hot-reload)."""

from __future__ import annotations

import json
from collections.abc import Iterator
import shutil
import sys
from pathlib import Path

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_CLIENT_ID, CONF_CLIENT_SECRET
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components
from custom_components import flair

DOMAIN = "flair"
PACKAGE = "custom_components.flair"
VERSION = json.loads((Path(flair.__file__).parent / "manifest.json").read_text())[
    "version"
]
ENTRY_DATA = {CONF_CLIENT_ID: "off", CONF_CLIENT_SECRET: "secret"}
REAL = Path(flair.__file__).parent

STUB_INIT = """

PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass, entry):
    hot_reload.async_register(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await hot_reload.async_setup_entry_done(hass)
    return True


async def async_unload_entry(hass, entry):
    if ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hot_reload.unload_entry_done(hass, entry)
    return ok
"""

STUB_SENSOR = """
from homeassistant.components.sensor import SensorEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([Stub(entry)])


class Stub(SensorEntity):
    _attr_native_value = "1"

    def __init__(self, entry):
        self._attr_unique_id = entry.entry_id
        self._attr_name = entry.title
"""


# The reload tests run on a copy of the package in a temporary folder, with a stub
# setup (one sensor per entry) in place of the integration's own, so no device or
# cloud is needed. The copy keeps the real reload_code and everything it reloads.
@pytest.fixture
def copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Point custom_components at a stubbed copy of the package; undo it afterwards."""
    root = tmp_path / "custom_components"
    shutil.copytree(REAL, root / DOMAIN, ignore=shutil.ignore_patterns("__pycache__"))
    with (root / DOMAIN / "__init__.py").open("a") as init:
        init.write("\nfrom homeassistant.const import Platform\n" + STUB_INIT)
    (root / DOMAIN / "sensor.py").write_text(STUB_SENSOR)
    saved = {n: m for n, m in sys.modules.items() if n.startswith(PACKAGE)}
    for name in saved:
        del sys.modules[name]
    monkeypatch.setattr(custom_components, "__path__", [str(root)])
    # A reload that succeeds registers the new flow class for good; undo it afterwards.
    if old_flow := config_entries.HANDLERS.get(DOMAIN):
        monkeypatch.setitem(config_entries.HANDLERS, DOMAIN, old_flow)
    yield root / DOMAIN
    for name in [n for n in sys.modules if n.startswith(PACKAGE)]:
        del sys.modules[name]
    sys.modules.update(saved)


@pytest.fixture
async def init_integration(hass: HomeAssistant, copy: Path) -> MockConfigEntry:
    """A set-up entry titled "First"."""
    return await add_entry(hass, "First")


async def add_entry(
    hass: HomeAssistant, title: str, entry_id: str | None = None
) -> MockConfigEntry:
    """Set up another entry of the domain."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=title,
        version=2.1,
        unique_id=title,
        data={CONF_CLIENT_ID: title, CONF_CLIENT_SECRET: "secret"},
        entry_id=entry_id or f"{title.lower()}_entry_id",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_reload_code_is_registered_and_keeps_the_entry_loaded(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    old = sys.modules[PACKAGE]
    assert hass.services.has_service(DOMAIN, "reload_code")

    await hass.services.async_call(DOMAIN, "reload_code", {}, blocking=True)
    await hass.async_block_till_done()

    assert init_integration.state is ConfigEntryState.LOADED
    assert sys.modules[PACKAGE] is not old
