"""
A home of the new thermostats only (DEV-019): five air conditioners, a heater.

As the owner's home: five air conditioner thermostats and a universal one,
capacity 1. They load as before and share the capacity in turn.
"""

# ruff: noqa: S101

from __future__ import annotations

from typing import TYPE_CHECKING


import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.bestiarium_climate.const import (
    DOMAIN,
    EVENT_DEVICE_ROTATED_IN,
    SUBENTRY_TYPE_AC,
    SUBENTRY_TYPE_UNIVERSAL,
)

from .test_ac_thermostat import MINUTE, OFF, Units, units

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

__all__ = ["units"]

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

ACS = ("ac_1", "ac_2", "ac_3", "ac_4", "ac_5")


def _entities(hass: HomeAssistant) -> dict[str, tuple[str, str]]:
    """Return the entity_id of each entity of Climate: (domain, unique_id)."""
    return {
        entity.entity_id: (entity.domain, entity.unique_id)
        for entity in er.async_get(hass).entities.values()
        if entity.platform == DOMAIN
    }


async def test_a_home_of_new_thermostats_loads_as_before(
    hass: HomeAssistant, units: Units
) -> None:
    """Criterion 2: every thermostat, its entities and settings; after a restart too."""
    await units.setup(capacity=1, units=ACS, floor=True)
    types = {
        sub.subentry_id: sub.subentry_type for sub in units.entry.subentries.values()
    }
    assert types == {
        **dict.fromkeys(ACS, SUBENTRY_TYPE_AC),
        "floor_1": SUBENTRY_TYPE_UNIVERSAL,
    }
    assert set(_entities(hass).values()) == {
        *(("climate", unit) for unit in (*ACS, "floor_1")),
        *(("sensor", f"{unit}_control_state") for unit in (*ACS, "floor_1")),
        *(("select", f"{ac}_auto_mode") for ac in ACS),
        ("number", f"{units.entry.entry_id}_capacity"),
    }
    for unit in (*ACS, "floor_1"):
        assert hass.states.get(units.climate(unit)).state == "auto"
        assert units.state(unit) == "normal"
    assert len(hass.states.async_all("number")) == 1
    assert float(hass.states.async_all("number")[0].state) == 1
    await units.select_auto_mode("ac_2", "cooling")
    await units.target("ac_3", 23)
    entities = _entities(hass)

    await units.reload()

    assert _entities(hass) == entities
    assert hass.states.get(units.auto_mode("ac_2")).state == "cooling"
    assert hass.states.get(units.climate("ac_3")).attributes["temperature"] == 23
    for unit in (*ACS, "floor_1"):
        assert hass.states.get(units.climate(unit)).state == "auto"
    assert not [
        issue
        for (domain, _), issue in ir.async_get(hass).issues.items()
        if domain == DOMAIN
    ]


async def test_air_conditioners_take_the_capacity_in_turn(units: Units) -> None:
    """Criterion 3: capacity 1, three want heat: one at a time, rotated after 10 min."""
    acs = ACS[:3]
    await units.setup(capacity=1, units=acs)
    (first,) = units.running()

    await units.tick(8 * MINUTE)
    assert units.running() == {first}

    await units.tick(4 * MINUTE)
    (second,) = units.running()
    assert second != first
    assert units.frames(first)[-1] == OFF
    assert EVENT_DEVICE_ROTATED_IN in units.events

    await units.tick(12 * MINUTE)
    (third,) = units.running()
    assert third != second
