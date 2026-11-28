"""Fixtures for bestiarium_climate tests."""

from types import SimpleNamespace

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant

from custom_components.bestiarium_climate.const import (
    CONF_CAPACITY,
    CONF_MIN_WORKING_TIME,
    CONF_RECOVERY_TIMEOUT,
    DOMAIN,
    SUBENTRY_TYPE_UNIVERSAL,
    ClimateMode,
)


def _make_subentry(
    subentry_id: str,
    subentry_type: str,
    title: str,
    data: dict,
) -> SimpleNamespace:
    """Create a minimal subentry-like object for entity tests."""
    obj = SimpleNamespace()
    obj.subentry_id = subentry_id
    obj.subentry_type = subentry_type
    obj.title = title
    obj.data = data
    return obj


@pytest.fixture
async def climate_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Create a bestiarium_climate config entry (no subentries)."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        minor_version=2,
        data={
            CONF_CAPACITY: 2,
            CONF_MIN_WORKING_TIME: {"hours": 0, "minutes": 20, "seconds": 0},
            CONF_RECOVERY_TIMEOUT: {"hours": 1, "minutes": 0, "seconds": 0},
        },
    )
    entry.add_to_hass(hass)
    if not hasattr(entry, "subentries"):
        entry.subentries = {}
    yield entry
    # Unload so BalancingCoordinator timer is stopped (no lingering timer at teardown)
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.fixture
def thermostat_subentry() -> SimpleNamespace:
    """One universal thermostat (temperature_sensor=sensor.temp, target_switch=switch.room)."""
    return _make_subentry(
        subentry_id="thermo_01",
        subentry_type=SUBENTRY_TYPE_UNIVERSAL,
        title="Room Thermostat",
        data={
            "name": "Room Thermostat",
            "temperature_sensor": "sensor.temp",
            "target_switch": "switch.room",
            "thermostat_mode": ClimateMode.HEATING,
            "cold_tolerance": 0.3,
            "hot_tolerance": 0.3,
        },
    )


@pytest.fixture
async def climate_entry_with_thermostat(
    hass: HomeAssistant, thermostat_subentry: SimpleNamespace
) -> MockConfigEntry:
    """Entry with one thermostat subentry (subentries set before add_to_hass)."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        minor_version=2,
        data={
            CONF_CAPACITY: 2,
            CONF_MIN_WORKING_TIME: {"hours": 0, "minutes": 20, "seconds": 0},
            CONF_RECOVERY_TIMEOUT: {"hours": 1, "minutes": 0, "seconds": 0},
        },
    )
    entry.subentries = {thermostat_subentry.subentry_id: thermostat_subentry}
    entry.add_to_hass(hass)
    yield entry
    await hass.config_entries.async_unload(entry.entry_id)
