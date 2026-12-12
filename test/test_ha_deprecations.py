"""Home Assistant 2026.12 deprecation: DeviceInfo is a dataclass, not a dict.

On HA 2026.12.2, homeassistant/helpers/device_registry.py:349-368 makes DeviceInfo
a slots dataclass (via_device_id a field defaulting to Undefined) whose dict-style
__setitem__ (:221-227) logs "sets DeviceInfo['via_device_id']; set the attribute
instead" until 2027.12. The fork's minimum (hacs.json) is 2026.9.0, where
DeviceInfo is a TypedDict (a plain dict at runtime, no attributes), so the key
stays the form there: chosen by the object's type, never by HA's version.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
import types
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from homeassistant.helpers import device_registry as dr

from custom_components.automate import base
from custom_components.automate.const import DOMAIN

from .conftest import HUB_ID, feed, shade_id

BASE_SOURCE = Path(base.__file__)


class _Undefined:
    def __repr__(self) -> str:
        return "Undefined"


UNDEFINED_STANDIN = _Undefined()
MAPPING_USE: list[tuple[str, Any]] = []


@dataclass(eq=False, slots=True)
class DataclassDeviceInfo:
    """DeviceInfo as HA 2026.12 has it: a slots dataclass whose item access is deprecated."""

    identifiers: Any = UNDEFINED_STANDIN
    name: Any = UNDEFINED_STANDIN
    manufacturer: Any = UNDEFINED_STANDIN
    model: Any = UNDEFINED_STANDIN
    sw_version: Any = UNDEFINED_STANDIN
    via_device_id: Any = UNDEFINED_STANDIN

    def __setitem__(self, key: str, value: Any) -> None:
        MAPPING_USE.append(("set", key))
        setattr(self, key, value)

    def __getitem__(self, key: str) -> Any:
        MAPPING_USE.append(("get", key))
        return getattr(self, key)


@pytest.fixture(autouse=True)
def _clear_mapping_use():
    MAPPING_USE.clear()
    yield
    MAPPING_USE.clear()


def _compat():
    from custom_components.automate import ha_compat

    return ha_compat


# --- the helper --------------------------------------------------------------


def test_via_device_id_is_set_as_an_attribute_on_a_dataclass_device_info() -> None:
    info = DataclassDeviceInfo(identifiers={(DOMAIN, "x")}, name="Kitchen")

    _compat().set_via_device_id(info, "hub-device-id")

    assert info.via_device_id == "hub-device-id"
    assert MAPPING_USE == []
    assert info.identifiers == {(DOMAIN, "x")}
    assert info.name == "Kitchen"


def test_via_device_id_is_set_as_a_key_on_a_typeddict_device_info() -> None:
    """HA 2026.9 (the declared minimum) to 2026.11: DeviceInfo is a TypedDict, a plain dict."""
    info = {"identifiers": {(DOMAIN, "x")}, "name": "Kitchen"}

    _compat().set_via_device_id(info, "hub-device-id")

    assert info == {
        "identifiers": {(DOMAIN, "x")},
        "name": "Kitchen",
        "via_device_id": "hub-device-id",
    }


# --- the shade's device_info -------------------------------------------------


def _shade(hass, entry_id):
    """Just what AutomateBase.device_info reads from an entity."""
    roller = types.SimpleNamespace(
        name="Kitchen",
        devicetype="DC motor",
        version="23",
        hub=types.SimpleNamespace(id=HUB_ID),
    )
    return types.SimpleNamespace(
        hass=hass, config_entry_id=entry_id, shade_id=shade_id("ABC"), roller=roller
    )


def _hub_entry(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={"host": "192.0.2.10"}, unique_id=HUB_ID)
    entry.add_to_hass(hass)
    return entry


@pytest.mark.parametrize("info_type", ["dataclass", "dict"])
async def test_shade_device_info_links_to_the_hub_device(hass, monkeypatch, info_type):
    """The link is the hub device's registry id, set without item access on a dataclass."""
    if info_type == "dataclass":
        monkeypatch.setattr(base, "DeviceInfo", DataclassDeviceInfo)
    else:
        monkeypatch.setattr(base, "DeviceInfo", dict)
    entry = _hub_entry(hass)
    hub_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, HUB_ID)}
    )

    info = base.AutomateBase.device_info.fget(_shade(hass, entry.entry_id))

    if info_type == "dataclass":
        assert MAPPING_USE == []
        assert info.via_device_id == hub_device.id
        assert info.identifiers == {(DOMAIN, shade_id("ABC"))}
        assert (info.name, info.manufacturer, info.model, info.sw_version) == (
            "Kitchen", "Rollease Acmeda", "DC motor", "23",
        )
    else:
        assert info == {
            "identifiers": {(DOMAIN, shade_id("ABC"))},
            "name": "Kitchen",
            "manufacturer": "Rollease Acmeda",
            "model": "DC motor",
            "sw_version": "23",
            "via_device_id": hub_device.id,
        }


@pytest.mark.parametrize("info_type", ["dataclass", "dict"])
async def test_no_link_while_the_hub_device_is_not_registered(hass, monkeypatch, info_type):
    """Unchanged: no via_device_id at all when the hub device is not found."""
    monkeypatch.setattr(
        base, "DeviceInfo", DataclassDeviceInfo if info_type == "dataclass" else dict
    )
    entry = _hub_entry(hass)

    info = base.AutomateBase.device_info.fget(_shade(hass, entry.entry_id))

    if info_type == "dataclass":
        assert info.via_device_id is UNDEFINED_STANDIN
        assert MAPPING_USE == []
    else:
        assert "via_device_id" not in info


def test_device_info_never_uses_item_access() -> None:
    """AutomateBase.device_info neither sets nor reads info[...]."""
    tree = ast.parse(BASE_SOURCE.read_text())
    (cls,) = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "AutomateBase"]
    (prop,) = [
        n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "device_info"
    ]
    subscripts = [
        ast.unparse(n)
        for n in ast.walk(prop)
        if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and n.value.id == "info"
    ]
    assert subscripts == []


@pytest.mark.usefixtures("no_network")
async def test_a_shade_device_logs_no_device_info_deprecation(hass, config_entry, caplog):
    """On the real Home Assistant in the venv: a shade's device comes up linked, with no warning.

    On 2026.12 and later this fails if base.py sets the dict key; earlier it checks the link."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    hub = hass.data[DOMAIN][config_entry.entry_id]
    await feed(hass, hub, {"ABC": {"rs": -82, "ol": True, "mp": 30}}, names={"ABC": "Kitchen"})

    dev_reg = dr.async_get(hass)
    hub_device = dev_reg.async_get_device_by_identifier((DOMAIN, HUB_ID), config_entry.entry_id)
    shade_device = dev_reg.async_get_device_by_identifier(
        (DOMAIN, shade_id("ABC")), config_entry.entry_id
    )
    assert shade_device.via_device_id == hub_device.id
    assert "via_device_id" not in caplog.text
