"""Tests for the Bestiarium Climate climate platform (the thermostats' base)."""

# ruff: noqa: S101

import pytest
from homeassistant.components.climate import HVACAction, HVACMode
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import (
    mock_restore_cache_with_extra_data,
)


pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


async def test_thermostat_creation_from_subentry(
    hass: HomeAssistant,
    climate_entry_with_thermostat,
) -> None:
    """A thermostat is created from its subentry (hass, entry, subentry)."""
    hass.states.async_set(
        "sensor.temp",
        "20",
        {"device_class": "temperature", "unit_of_measurement": "°C"},
    )
    hass.states.async_set("switch.room", "off")

    await hass.config_entries.async_setup(climate_entry_with_thermostat.entry_id)
    await hass.async_block_till_done()

    states = hass.states.async_all("climate")
    assert len(states) == 1
    state = states[0]
    assert state.attributes.get("hvac_modes") == ["auto", "heat", "off"]


async def test_thermostat_temperature_tracking_updates_cur_temp(
    hass: HomeAssistant,
    climate_entry_with_thermostat,
) -> None:
    """Test temperature sensor updates current temp and hvac_action."""
    hass.states.async_set(
        "sensor.temp",
        "19",
        {"device_class": "temperature", "unit_of_measurement": "°C"},
    )
    hass.states.async_set("switch.room", "off")

    await hass.config_entries.async_setup(climate_entry_with_thermostat.entry_id)
    await hass.async_block_till_done()

    state = hass.states.async_all("climate")[0]
    assert float(state.attributes.get("current_temperature", 0)) == 19.0

    # Set target above current -> heating demand -> hvac_action heating (after mode auto)
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {
            "entity_id": state.entity_id,
            "temperature": 22,
        },
        blocking=True,
    )
    await hass.services.async_call(
        "climate",
        "set_hvac_mode",
        {"entity_id": state.entity_id, "hvac_mode": HVACMode.AUTO},
        blocking=True,
    )
    await hass.async_block_till_done()
    state = hass.states.get(state.entity_id)
    assert state.attributes.get("hvac_action") == HVACAction.HEATING


async def test_thermostat_hvac_action_idle_when_temp_met(
    hass: HomeAssistant,
    climate_entry_with_thermostat,
) -> None:
    """Test hvac_action is IDLE when current temp meets target (no demand)."""
    hass.states.async_set(
        "sensor.temp",
        "21",
        {"device_class": "temperature", "unit_of_measurement": "°C"},
    )
    hass.states.async_set("switch.room", "off")

    await hass.config_entries.async_setup(climate_entry_with_thermostat.entry_id)
    await hass.async_block_till_done()

    state = hass.states.async_all("climate")[0]
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": state.entity_id, "temperature": 20},
        blocking=True,
    )
    await hass.services.async_call(
        "climate",
        "set_hvac_mode",
        {"entity_id": state.entity_id, "hvac_mode": HVACMode.AUTO},
        blocking=True,
    )
    await hass.async_block_till_done()
    state = hass.states.get(state.entity_id)
    # 21 >= 20 + tolerance -> no heating demand -> idle
    assert state.attributes.get("hvac_action") == HVACAction.IDLE


async def test_thermostat_has_no_internal_attributes(
    hass: HomeAssistant,
    climate_entry_with_thermostat,
) -> None:
    """The balancer's internals are in a Store, not in the climate's attributes."""
    hass.states.async_set(
        "sensor.temp",
        "20",
        {"device_class": "temperature", "unit_of_measurement": "°C"},
    )
    hass.states.async_set("switch.room", "off")

    await hass.config_entries.async_setup(climate_entry_with_thermostat.entry_id)
    await hass.async_block_till_done()

    attrs = hass.states.async_all("climate")[0].attributes
    assert (
        not {
            "expected_switch_state",
            "switch_state_change_tries",
            "switch_not_responding",
            "expected_switch_state_changed_at",
            "recovery_time",
        }
        & attrs.keys()
    )


async def test_thermostat_set_hvac_mode(
    hass: HomeAssistant,
    climate_entry_with_thermostat,
) -> None:
    """Test async_set_hvac_mode updates mode."""
    hass.states.async_set(
        "sensor.temp",
        "20",
        {"device_class": "temperature", "unit_of_measurement": "°C"},
    )
    hass.states.async_set("switch.room", "off")

    await hass.config_entries.async_setup(climate_entry_with_thermostat.entry_id)
    await hass.async_block_till_done()

    state = hass.states.async_all("climate")[0]
    await hass.services.async_call(
        "climate",
        "set_hvac_mode",
        {"entity_id": state.entity_id, "hvac_mode": HVACMode.OFF},
        blocking=True,
    )
    await hass.async_block_till_done()
    state = hass.states.get(state.entity_id)
    assert state.state == HVACMode.OFF
    assert state.attributes.get("hvac_action") == HVACAction.OFF


async def test_target_before_a_preset_survives_a_restart(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """The target to go back to after a preset is kept across a reload (audit)."""
    climate_entry_with_thermostat.subentries["thermo_01"].data["eco_temp"] = 16.0
    hass.states.async_set("sensor.temp", "20")
    hass.states.async_set("switch.room", "off")
    await hass.config_entries.async_setup(climate_entry_with_thermostat.entry_id)
    await hass.async_block_till_done()
    entity_id = hass.states.async_all("climate")[0].entity_id
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": entity_id, "temperature": 22},
        blocking=True,
    )
    await hass.services.async_call(
        "climate",
        "set_preset_mode",
        {"entity_id": entity_id, "preset_mode": "eco"},
        blocking=True,
    )

    await hass.config_entries.async_reload(climate_entry_with_thermostat.entry_id)
    await hass.async_block_till_done()
    await hass.services.async_call(
        "climate",
        "set_preset_mode",
        {"entity_id": entity_id, "preset_mode": "none"},
        blocking=True,
    )

    assert hass.states.get(entity_id).attributes["temperature"] == 22


async def test_mode_and_target_survive_a_restart_without_temperature(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """Unavailable at shutdown (no temperature): auto and 23 °C come back."""
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State("climate.room_thermostat", STATE_UNAVAILABLE),
                {"hvac_mode": "auto", "temperature": 23.0, "preset_mode": None},
            )
        ],
    )
    await hass.config_entries.async_setup(climate_entry_with_thermostat.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get("climate.room_thermostat")
    assert state.state == "auto"
    assert state.attributes["temperature"] == 23.0


async def test_temperatures_unchanged(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """The current temperature, the target and its limits reach the state as set."""
    data = climate_entry_with_thermostat.subentries["thermo_01"].data
    data["min_temp"] = 16.0
    data["max_temp"] = 28.0
    hass.states.async_set("sensor.temp", "21.5")
    hass.states.async_set("switch.room", "off")
    await hass.config_entries.async_setup(climate_entry_with_thermostat.entry_id)
    await hass.async_block_till_done()
    entity_id = hass.states.async_all("climate")[0].entity_id

    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": entity_id, "temperature": 23},
        blocking=True,
    )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "climate",
            "set_temperature",
            {"entity_id": entity_id, "temperature": 29},
            blocking=True,
        )

    attributes = hass.states.get(entity_id).attributes
    assert attributes["current_temperature"] == 21.5
    assert attributes["temperature"] == 23
    assert attributes["min_temp"] == 16
    assert attributes["max_temp"] == 28


# The cycle of the temperature demand (DEV-021, FR-039): it starts beyond the
# target and the tolerance and goes on until the temperature reaches the target


async def _service(hass: HomeAssistant, service: str, entity_id: str, **data) -> None:
    await hass.services.async_call(
        "climate", service, {"entity_id": entity_id, **data}, blocking=True
    )
    await hass.async_block_till_done()


async def _thermostat(
    hass: HomeAssistant, entry, *, room: str = "21", target: float = 20, **data
) -> str:
    """Set the thermostat up in auto to the target; return its entity_id."""
    entry.subentries["thermo_01"].data.update(data)
    hass.states.async_set("sensor.temp", room)
    hass.states.async_set("switch.room", "off")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entity_id = hass.states.async_all("climate")[0].entity_id
    await _service(hass, "set_temperature", entity_id, temperature=target)
    await _service(hass, "set_hvac_mode", entity_id, hvac_mode=HVACMode.AUTO)
    return entity_id


def _action(hass: HomeAssistant, entity_id: str) -> str:
    return hass.states.get(entity_id).attributes["hvac_action"]


async def _actions(hass: HomeAssistant, entity_id: str, *rooms: str) -> list[str]:
    """Show the room temperatures one by one; return the action after each."""
    actions = []
    for room in rooms:
        hass.states.async_set("sensor.temp", room)
        await hass.async_block_till_done()
        actions.append(_action(hass, entity_id))
    return actions


async def test_heating_starts_below_the_target_minus_the_cold_tolerance(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """Target 20, cold tolerance 0.5: idle at 19.6, heating at 19.4."""
    entity_id = await _thermostat(
        hass, climate_entry_with_thermostat, cold_tolerance=0.5
    )
    assert await _actions(hass, entity_id, "19.6", "19.4") == ["idle", "heating"]


async def test_heating_goes_on_until_the_target(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """Heating from 19.4 goes on above 19.5; it ends at 20 exactly."""
    entity_id = await _thermostat(
        hass, climate_entry_with_thermostat, cold_tolerance=0.5
    )
    assert await _actions(hass, entity_id, "19.4", "19.7", "19.9", "20.0") == [
        "heating",
        "heating",
        "heating",
        "idle",
    ]


async def test_no_new_heating_inside_the_band(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """Between the target minus the tolerance and the target, none starts."""
    entity_id = await _thermostat(
        hass, climate_entry_with_thermostat, room="20.2", cold_tolerance=0.5
    )
    assert await _actions(hass, entity_id, "19.8", "19.6", "19.4", "20.0", "19.8") == [
        "idle",
        "idle",
        "heating",
        "idle",
        "idle",
    ]


async def test_cooling_starts_above_the_hot_tolerance_and_goes_to_the_target(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """Target 24, hot tolerance 0.5: cooling from 24.6 down to 24."""
    entity_id = await _thermostat(
        hass,
        climate_entry_with_thermostat,
        room="23",
        target=24,
        thermostat_mode="cooling",
        hot_tolerance=0.5,
    )
    assert await _actions(hass, entity_id, "24.4", "24.6", "24.2", "24.0", "24.2") == [
        "idle",
        "cooling",
        "cooling",
        "idle",
        "idle",
    ]


async def _heating_in_the_band(hass: HomeAssistant, entry, **data) -> str:
    """Target 20, tolerance 0.3: heating started at 19.4, the room now 19.8."""
    entity_id = await _thermostat(hass, entry, room="19.4", **data)
    assert await _actions(hass, entity_id, "19.8") == ["heating"]
    return entity_id


async def test_a_target_below_the_room_ends_the_heating(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """The target lowered to the room's temperature: idle at once."""
    entity_id = await _heating_in_the_band(hass, climate_entry_with_thermostat)
    await _service(hass, "set_temperature", entity_id, temperature=19.8)
    assert _action(hass, entity_id) == "idle"


async def test_a_new_target_keeps_the_cycle(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """Heating: a higher target is heated to; idle: a new target starts none."""
    entity_id = await _heating_in_the_band(hass, climate_entry_with_thermostat)
    await _service(hass, "set_temperature", entity_id, temperature=21)
    assert await _actions(hass, entity_id, "20.9", "21.0") == ["heating", "idle"]
    await _service(hass, "set_temperature", entity_id, temperature=21.2)
    assert _action(hass, entity_id) == "idle"


async def test_a_preset_keeps_the_cycle(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """A preset and back change the target only: heating goes on until it."""
    entity_id = await _heating_in_the_band(
        hass, climate_entry_with_thermostat, comfort_temp=21.0
    )
    await _service(hass, "set_preset_mode", entity_id, preset_mode="comfort")
    assert await _actions(hass, entity_id, "19.9") == ["heating"]
    await _service(hass, "set_preset_mode", entity_id, preset_mode="none")
    assert await _actions(hass, entity_id, "19.9", "20.0") == ["heating", "idle"]


async def test_off_and_back_starts_a_new_cycle(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """Heating in the band, off, auto again: idle until below the tolerance."""
    entity_id = await _heating_in_the_band(hass, climate_entry_with_thermostat)
    await _service(hass, "set_hvac_mode", entity_id, hvac_mode=HVACMode.OFF)
    await _service(hass, "set_hvac_mode", entity_id, hvac_mode=HVACMode.AUTO)
    assert await _actions(hass, entity_id, "19.8", "19.6") == ["idle", "heating"]


async def test_a_mode_change_starts_a_new_cycle(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """Auto to manual heat in the band: a new cycle; the same mode again: none."""
    entity_id = await _heating_in_the_band(hass, climate_entry_with_thermostat)
    await _service(hass, "set_hvac_mode", entity_id, hvac_mode=HVACMode.AUTO)
    assert _action(hass, entity_id) == "heating"
    await _service(hass, "set_hvac_mode", entity_id, hvac_mode=HVACMode.HEAT)
    assert _action(hass, entity_id) == "idle"


async def test_a_missing_reading_keeps_the_cycle(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """The sensor unavailable: the last reading counts; back in the band: heating."""
    entity_id = await _heating_in_the_band(hass, climate_entry_with_thermostat)
    assert await _actions(hass, entity_id, STATE_UNAVAILABLE, "19.9") == [
        "heating",
        "heating",
    ]


def _kept(**extra: object) -> tuple[State, dict[str, object]]:
    return (
        State("climate.room_thermostat", "auto"),
        {"hvac_mode": "auto", "temperature": 20.0, "preset_mode": None, **extra},
    )


async def test_the_cycle_survives_a_restart(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """Heating in the band at shutdown: heating after the start, until 20."""
    mock_restore_cache_with_extra_data(hass, [_kept(demand=True)])
    hass.states.async_set("sensor.temp", "19.8")
    hass.states.async_set("switch.room", "off")
    await hass.config_entries.async_setup(climate_entry_with_thermostat.entry_id)
    await hass.async_block_till_done()
    assert _action(hass, "climate.room_thermostat") == "heating"
    assert await _actions(hass, "climate.room_thermostat", "20.0") == ["idle"]


async def test_old_restore_data_starts_without_a_cycle(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """Kept before the cycle was: the mode and target come back, no cycle."""
    mock_restore_cache_with_extra_data(hass, [_kept()])
    hass.states.async_set("sensor.temp", "19.8")
    hass.states.async_set("switch.room", "off")
    await hass.config_entries.async_setup(climate_entry_with_thermostat.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get("climate.room_thermostat")
    assert (state.state, state.attributes["temperature"]) == ("auto", 20.0)
    assert state.attributes["hvac_action"] == "idle"


async def test_the_cycle_survives_a_reload(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """Heating in the band, the entry reloaded: still heating."""
    entity_id = await _heating_in_the_band(hass, climate_entry_with_thermostat)
    await hass.config_entries.async_reload(climate_entry_with_thermostat.entry_id)
    await hass.async_block_till_done()
    assert _action(hass, entity_id) == "heating"


async def test_every_reading_and_target_reaches_the_state_inside_a_cycle(
    hass: HomeAssistant, climate_entry_with_thermostat
) -> None:
    """Heating goes on: each new reading and target is shown at once."""
    entity_id = await _heating_in_the_band(hass, climate_entry_with_thermostat)
    for room in ("19.9", "19.7"):
        assert await _actions(hass, entity_id, room) == ["heating"]
        assert hass.states.get(entity_id).attributes["current_temperature"] == float(
            room
        )
    await _service(hass, "set_temperature", entity_id, temperature=20.5)
    attributes = hass.states.get(entity_id).attributes
    assert (attributes["hvac_action"], attributes["temperature"]) == ("heating", 20.5)
