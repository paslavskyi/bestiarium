"""
What powers a thermostat's switch: Bestiarium Devices, its repairs, renames.

A universal thermostat "Heater" reads its switch by its power sensor, as the
home's air conditioners on a socket: the Bestiarium device whose power sensor
it is powers it; its relay off is "No power", no fault.
"""

# ruff: noqa: S101

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import timedelta
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryDisabler,
    ConfigEntryState,
    ConfigSubentryData,
)
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, ServiceCall, State
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.script import SCRIPT_MODE_RESTART, Script, script_stack_cv
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.bestiarium_climate.const import (
    CONF_CAPACITY,
    CONF_MIN_WORKING_TIME,
    CONF_RECOVERY_TIMEOUT,
    DOMAIN,
    SUBENTRY_TYPE_UNIVERSAL,
    ClimateMode,
)
from custom_components.bestiarium_climate.control import async_get_thermostat_memory
from custom_components.bestiarium_climate.devices import (
    expected_power,
    power_cut,
    power_device,
    power_supply,
)
from custom_components.bestiarium_climate.repairs import (
    SocketRepairFlow,
    StaleRepairFlow,
    ThermostatSwitchRepairFlow,
    async_create_fix_flow,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

SWITCH = "switch.floor"
POWER = "sensor.floor_power"
POWER_B = "sensor.floor_b_power"
SWITCH_B = "switch.floor_b"
RELAY = "switch.ac_relay"
DELAY = 10

Setup = Callable[..., Awaitable[ConfigEntry]]


def _thermostat(
    name: str = "Heater", *, switch: str = SWITCH, power: str = POWER
) -> ConfigSubentryData:
    return ConfigSubentryData(
        subentry_id=name,
        subentry_type=SUBENTRY_TYPE_UNIVERSAL,
        title=name,
        unique_id=None,
        data={
            "name": name,
            "temperature_sensor": "sensor.temp",
            "target_switch": switch,
            "thermostat_mode": ClimateMode.HEATING,
            "cold_tolerance": 0.3,
            "hot_tolerance": 0.3,
            "power_entity": power,
            "min_power": 50.0,
            "power_hysteresis_percent": 20,
            "power_delay_seconds": DELAY,
            "power_tolerance_seconds": 60,
        },
    )


def _second_thermostat() -> ConfigSubentryData:
    return _thermostat("Second", switch=SWITCH_B, power=POWER_B)


@pytest.fixture
async def setup(hass: HomeAssistant) -> AsyncGenerator[Setup]:
    """Set up an entry with the given thermostats; unload it at the end."""
    entries: list[MockConfigEntry] = []

    async def _setup(*subentries: ConfigSubentryData, power: str = "0") -> ConfigEntry:
        hass.states.async_set(POWER, power)
        for switch in (SWITCH, SWITCH_B):
            if hass.states.get(switch) is None:
                hass.states.async_set(switch, STATE_OFF)
        entry = MockConfigEntry(
            domain=DOMAIN,
            minor_version=2,
            data={
                CONF_CAPACITY: 2,
                CONF_MIN_WORKING_TIME: {"hours": 0, "minutes": 20, "seconds": 0},
                CONF_RECOVERY_TIMEOUT: {"hours": 1, "minutes": 0, "seconds": 0},
            },
            subentries_data=list(subentries),
        )
        entry.add_to_hass(hass)
        entries.append(entry)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    yield _setup
    for entry in entries:
        if hass.config_entries.async_get_entry(entry.entry_id):
            await hass.config_entries.async_unload(entry.entry_id)


class Switches:
    """The commands to the thermostats' switches: "heat" is on, "off" is off."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Take the switch services."""
        self.heat: list[str] = []
        self.off: list[str] = []
        # What a switch does before it takes a command (a long sequence)
        self.before: dict[str, Callable[[], Awaitable[None]]] = {}
        hass.services.async_register("switch", "turn_on", self._turn_on)
        hass.services.async_register("switch", "turn_off", self._turn_off)

    async def _turn_on(self, call: ServiceCall) -> None:
        await self._take(call, self.heat)

    async def _turn_off(self, call: ServiceCall) -> None:
        await self._take(call, self.off)

    async def _take(self, call: ServiceCall, calls: list[str]) -> None:
        entity_id = call.data["entity_id"]
        if before := self.before.get(entity_id):
            await before()
        calls.append(entity_id)


@pytest.fixture
def services(hass: HomeAssistant) -> Switches:
    """Record the commands to the switches."""
    return Switches(hass)


def _later(hass: HomeAssistant, seconds: float) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))


def _reads_on(hass: HomeAssistant) -> bool:
    """Return whether the heater's switch reads on (by its power)."""
    (coordinator,) = hass.data[DOMAIN].values()
    shown = coordinator.controls["Heater"].source.state()
    return shown is not None and shown.on


async def _relay_powers_the_switch(hass: HomeAssistant, *, on: bool) -> None:
    """Add the Bestiarium device whose power sensor the thermostat reads."""
    hass.states.async_set(RELAY, STATE_ON if on else STATE_OFF)
    MockConfigEntry(
        domain="bestiarium_devices",
        title="AC power",
        data={"switch_entity_id": RELAY, "power_sensor_entity_id": POWER},
        disabled_by=ConfigEntryDisabler.USER,
    ).add_to_hass(hass)


def _control_state(hass: HomeAssistant) -> State:
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, "Heater_control_state"
    )
    return hass.states.get(entity_id)


async def _heat(hass: HomeAssistant, entity_id: str = "climate.heater") -> None:
    hass.states.async_set("sensor.temp", "15")
    await hass.services.async_call(
        "climate",
        "set_hvac_mode",
        {"entity_id": entity_id, "hvac_mode": "auto"},
        blocking=True,
    )
    await hass.async_block_till_done()


async def test_the_options_do_not_reload_the_entry(
    hass: HomeAssistant, setup: Setup
) -> None:
    """The control settings are read on use: changing them reloads nothing."""
    entry = await setup(_thermostat())
    coordinator = hass.data[DOMAIN][entry.entry_id]

    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"attempts": 3, "tolerance_seconds": 30, "hysteresis_seconds": 30},
    )
    await hass.async_block_till_done()

    assert hass.data[DOMAIN][entry.entry_id] is coordinator


async def test_no_start_while_the_power_is_cut(
    hass: HomeAssistant, setup: Setup, services: Switches
) -> None:
    """Decision 28: the device powering the AC is off: "No power", no command; back."""
    await _relay_powers_the_switch(hass, on=False)
    await setup(_thermostat())
    await _heat(hass)
    _later(hass, 3 * 60)
    await hass.async_block_till_done()

    assert services.heat == []
    state = _control_state(hass)
    assert state.state == "no_power"
    assert state.attributes["failed_attempts"] == 0

    hass.states.async_set(RELAY, STATE_ON)
    _later(hass, 4 * 60)
    await hass.async_block_till_done()
    assert len(services.heat) == 1
    assert _control_state(hass).state == "normal"


async def test_a_power_cut_is_no_failed_attempt(
    hass: HomeAssistant,
    setup: Setup,
    services: Switches,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Review 18: the AC heats, its power is cut (0 W): no attempt, no "unresponsive"."""
    await _relay_powers_the_switch(hass, on=True)
    await setup(_thermostat())
    await _heat(hass)
    assert len(services.heat) == 1
    hass.states.async_set(POWER, "1000")  # the AC runs
    freezer.tick(timedelta(seconds=DELAY + 1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _reads_on(hass)

    hass.states.async_set(RELAY, STATE_OFF)
    hass.states.async_set(POWER, "0")
    for _ in range(10):
        freezer.tick(timedelta(minutes=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    state = _control_state(hass)
    assert state.state == "no_power"
    assert state.attributes["failed_attempts"] == 0
    assert len(services.heat) == 1


async def test_a_thermostat_on_a_device_relay_is_a_repair(
    hass: HomeAssistant, setup: Setup
) -> None:
    """Review 18: a device made later on its relay: a fixable issue, fixed in its form."""
    hass.states.async_set(RELAY, STATE_OFF)
    hass.states.async_set("switch.own", STATE_OFF)
    MockConfigEntry(
        domain="bestiarium_devices",
        title="Floor 1",
        data={"switch_entity_id": RELAY},
        disabled_by=ConfigEntryDisabler.USER,
    ).add_to_hass(hass)
    entry = await setup(_thermostat(switch=RELAY))
    await _heat(hass)

    issue = ir.async_get(hass).async_get_issue(DOMAIN, "switch_is_device_Heater")
    assert issue is not None
    assert issue.is_fixable
    assert await async_setup_component(hass, "repairs", {})
    flows = repairs_flow_manager(hass)
    result = await flows.async_init(
        DOMAIN, context={"issue_id": "switch_is_device_Heater"}
    )
    assert result["step_id"] == "target_switch"
    result = await flows.async_configure(
        result["flow_id"], {"target_switch": "switch.own"}
    )
    await hass.async_block_till_done()

    assert result["type"] == "create_entry"
    assert entry.subentries["Heater"].data["target_switch"] == "switch.own"
    assert ir.async_get(hass).async_get_issue(DOMAIN, "switch_is_device_Heater") is None


def _device(
    hass: HomeAssistant, title: str, *, power: str = POWER, relay: str = RELAY
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain="bestiarium_devices",
        title=title,
        data={"switch_entity_id": relay, "power_sensor_entity_id": power},
        disabled_by=ConfigEntryDisabler.USER,
    )
    entry.add_to_hass(hass)
    return entry


async def test_the_power_comes_back_and_it_starts_at_once(
    hass: HomeAssistant, setup: Setup, services: Switches
) -> None:
    """C1: the relay of its power back on: a cycle at once, not in a minute."""
    await _relay_powers_the_switch(hass, on=False)
    await setup(_thermostat())
    await _heat(hass)
    assert services.heat == []

    hass.states.async_set(RELAY, STATE_ON)
    await hass.async_block_till_done()

    assert len(services.heat) == 1


async def _power_follows(hass: HomeAssistant) -> None:
    """Let the changes of the devices in a row make their one decision."""
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=2))
    await hass.async_block_till_done()


async def test_a_device_added_later_powers_the_switch(
    hass: HomeAssistant, setup: Setup, services: Switches
) -> None:
    """A6: a device added after the start is followed: no start while its relay is off."""
    hass.states.async_set(RELAY, STATE_OFF)
    await setup(_thermostat())
    device = MockConfigEntry(
        domain="bestiarium_devices",
        title="AC power",
        data={"switch_entity_id": RELAY, "power_sensor_entity_id": POWER},
        disabled_by=ConfigEntryDisabler.USER,
    )
    await hass.config_entries.async_add(device)
    await _power_follows(hass)
    await _heat(hass)
    assert services.heat == []

    hass.states.async_set(RELAY, STATE_ON)
    await hass.async_block_till_done()
    assert len(services.heat) == 1


async def test_a_renamed_relay_is_followed(
    hass: HomeAssistant, setup: Setup, services: Switches
) -> None:
    """A6: the device's relay renamed (Devices follows it): the new one counts."""
    await _relay_powers_the_switch(hass, on=False)
    await setup(_thermostat())
    await _heat(hass)
    assert services.heat == []

    (device,) = hass.config_entries.async_entries("bestiarium_devices")
    hass.states.async_set("switch.ac_relay_renamed", STATE_ON)
    hass.config_entries.async_update_entry(
        device, data={**device.data, "switch_entity_id": "switch.ac_relay_renamed"}
    )
    await _power_follows(hass)
    assert len(services.heat) == 1


async def test_devices_changed_in_a_row_make_one_decision(
    hass: HomeAssistant, setup: Setup
) -> None:
    """A6: several changes of the devices at once: one search, one cycle."""
    await _relay_powers_the_switch(hass, on=True)
    entry = await setup(_thermostat())
    coordinator = hass.data[DOMAIN][entry.entry_id]
    (device,) = hass.config_entries.async_entries("bestiarium_devices")
    others = [_device(hass, f"Other {n}", power=f"sensor.other_{n}") for n in range(3)]
    with patch.object(coordinator, "_cycle", wraps=coordinator._cycle) as cycle:
        for n, other in enumerate([device, *others]):
            hass.config_entries.async_update_entry(
                other, data={**other.data, "switch_entity_id": f"switch.relay_{n}"}
            )
        await _power_follows(hass)

    assert cycle.call_count == 1


async def test_two_devices_on_one_power_sensor_are_no_power(
    hass: HomeAssistant, setup: Setup
) -> None:
    """C4: the power device only if it is the one device with that sensor."""
    await setup(_thermostat())
    one = _device(hass, "AC power")
    assert power_device(hass, POWER) is one

    _device(hass, "Another", relay="switch.other")
    assert power_device(hass, POWER) is None
    assert not power_cut(hass, power_supply(hass, SWITCH, POWER, None))


async def test_the_large_default_of_devices_is_no_power(
    hass: HomeAssistant, setup: Setup
) -> None:
    """C8: the devices' 2000 W default is no knowledge: the thermostat's counts."""
    await setup(_thermostat())
    device = _device(hass, "AC power")
    er.async_get(hass).async_get_or_create(
        "sensor",
        "bestiarium_devices",
        f"{device.entry_id}_expected_power",
        suggested_object_id="ac_power_expected_power",
    )
    hass.states.async_set(
        "sensor.ac_power_expected_power",
        "2000",
        {"estimate_source": "large_device_default"},
    )
    assert expected_power(hass, device.entry_id) is None

    hass.states.async_set(
        "sensor.ac_power_expected_power", "1150", {"estimate_source": "memory"}
    )
    assert expected_power(hass, device.entry_id) == 1150.0


# HA 2026.11 removes the thermostat before the reload, which then leaves the
# polling of its emptied platform running
@pytest.mark.parametrize("expected_lingering_timers", [True])
async def test_the_repairs_of_a_removed_thermostat_go(
    hass: HomeAssistant, setup: Setup
) -> None:
    """C6: the thermostat on a device relay removed: its issue goes with it."""
    hass.states.async_set(RELAY, STATE_OFF)
    _device(hass, "Floor 1", power="sensor.floor_1_power")
    entry = await setup(_thermostat(switch=RELAY))
    assert ir.async_get(hass).async_get_issue(DOMAIN, "switch_is_device_Heater")

    hass.config_entries.async_remove_subentry(entry, "Heater")
    await hass.async_block_till_done()

    assert ir.async_get(hass).async_get_issue(DOMAIN, "switch_is_device_Heater") is None


async def test_the_repairs_of_a_removed_entry_go(
    hass: HomeAssistant, setup: Setup
) -> None:
    """C6: the climate entry removed: its issues go."""
    hass.states.async_set(RELAY, STATE_OFF)
    _device(hass, "Floor 1", power="sensor.floor_1_power")
    entry = await setup(_thermostat(switch=RELAY))
    assert ir.async_get(hass).async_get_issue(DOMAIN, "switch_is_device_Heater")

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert ir.async_get(hass).async_get_issue(DOMAIN, "switch_is_device_Heater") is None


async def test_a_reload_during_a_long_on_turns_nothing_off(
    hass: HomeAssistant, setup: Setup, services: Switches
) -> None:
    """D2: A's "on" takes long (a scene, an IR), B heats; a reload: B gets no "off"."""
    started, never = asyncio.Event(), asyncio.Event()

    async def long_on() -> None:
        started.set()
        await never.wait()

    services.before[SWITCH] = long_on
    hass.states.async_set(POWER_B, "1000")
    hass.states.async_set("sensor.temp", "15")
    entry = await setup(_thermostat(), _second_thermostat())
    for name in ("climate.heater", "climate.second"):
        await hass.services.async_call(
            "climate", "set_hvac_mode", {"entity_id": name, "hvac_mode": "auto"}
        )
    await started.wait()
    offs = list(services.off)
    memory = await async_get_thermostat_memory(hass)
    assert memory.get("Second")["expected_on"] is True

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert services.off == offs
    assert memory.get("Second")["expected_on"] is True


async def test_a_short_glitch_of_the_power_relay_commands_nothing(
    hass: HomeAssistant, setup: Setup, services: Switches
) -> None:
    """D5: the cloud relay of a running AC "off" for a moment: no command."""
    await _relay_powers_the_switch(hass, on=True)
    await setup(_thermostat())
    await _heat(hass)
    hass.states.async_set(POWER, "1000")
    _later(hass, DELAY + 1)
    await hass.async_block_till_done()
    assert _reads_on(hass)

    hass.states.async_set(RELAY, STATE_OFF)
    await hass.async_block_till_done()
    hass.states.async_set(RELAY, STATE_ON)
    await hass.async_block_till_done()

    assert services.off == []
    assert len(services.heat) == 1


async def test_a_fix_of_a_gone_thermostat_removes_its_issue(
    hass: HomeAssistant, setup: Setup
) -> None:
    """D7: the fix finds its thermostat removed: it aborts and deletes its issue."""
    entry = await setup(_thermostat())
    ir.async_create_issue(
        hass,
        DOMAIN,
        "switch_is_device_gone",
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="switch_is_device",
        data={"entry_id": entry.entry_id, "subentry_id": "gone"},
    )
    assert await async_setup_component(hass, "repairs", {})
    flows = repairs_flow_manager(hass)

    result = await flows.async_init(
        DOMAIN, context={"issue_id": "switch_is_device_gone"}
    )

    assert result["type"] == "abort"
    assert ir.async_get(hass).async_get_issue(DOMAIN, "switch_is_device_gone") is None


@pytest.mark.parametrize(
    ("issue_id", "flow"),
    [
        ("socket_gone_Heater", SocketRepairFlow),
        ("switch_is_device_Heater", ThermostatSwitchRepairFlow),
        ("switch_shared_switch.floor", StaleRepairFlow),
    ],
)
async def test_each_issue_gets_its_own_fix(
    hass: HomeAssistant, issue_id: str, flow: type
) -> None:
    """Review 05: each kind of issue its fix; one of a removed kind none."""
    data = {"entry_id": "entry", "subentry_id": "Heater"}
    assert isinstance(await async_create_fix_flow(hass, issue_id, data), flow)


async def test_an_issue_of_a_removed_kind_goes(
    hass: HomeAssistant, setup: Setup
) -> None:
    """Review 05: a leftover issue of a removed kind: its fix deletes it."""
    await setup(_thermostat())
    ir.async_create_issue(
        hass,
        DOMAIN,
        "switch_shared_switch.floor",
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="switch_shared",
        data={"switch": SWITCH},
    )
    assert await async_setup_component(hass, "repairs", {})
    flows = repairs_flow_manager(hass)

    result = await flows.async_init(
        DOMAIN, context={"issue_id": "switch_shared_switch.floor"}
    )

    assert result["type"] == "abort"
    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, "switch_shared_switch.floor") is None
    )


async def test_a_start_cut_by_the_power_is_no_attempt(
    hass: HomeAssistant,
    setup: Setup,
    services: Switches,
    freezer: FrozenDateTimeFactory,
) -> None:
    """E3: the power cut during a start: no "on" again, no failed attempt."""
    await _relay_powers_the_switch(hass, on=True)
    await setup(_thermostat())
    await _heat(hass)
    assert len(services.heat) == 1
    freezer.tick(timedelta(seconds=5))
    hass.states.async_set(RELAY, STATE_OFF)  # the AC never started
    for _ in range(5):
        freezer.tick(timedelta(minutes=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    state = _control_state(hass)
    assert len(services.heat) == 1
    assert state.state == "no_power"
    assert state.attributes["failed_attempts"] == 0


async def test_a_heater_kept_on_without_power_after_a_restart(
    hass: HomeAssistant,
    setup: Setup,
    services: Switches,
    hass_storage: dict,
) -> None:
    """E3: wanted on in the memory, its switch off, its power cut: no "on"."""
    hass_storage["bestiarium_climate.thermostats"] = {
        "version": 1,
        "minor_version": 2,
        "data": {
            "Heater": {
                "expected_on": True,
                "expected_changed_at": dt_util.utcnow().isoformat(),
                "series": {"on": 1},
                "unresponsive": False,
                "deferred_until": None,
            }
        },
    }
    await _relay_powers_the_switch(hass, on=False)
    await setup(_thermostat())
    await _heat(hass)
    for minute in range(1, 6):
        _later(hass, minute * 60)
        await hass.async_block_till_done()

    state = _control_state(hass)
    assert services.heat == []
    assert state.state == "no_power"
    assert state.attributes["failed_attempts"] == 0


def _seconds(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> Callable[[int], Awaitable[None]]:
    async def seconds(count: int) -> None:
        for _ in range(count // 10):
            freezer.tick(timedelta(seconds=10))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()

    return seconds


async def test_the_power_back_waits_for_the_pause_after_the_off(
    hass: HomeAssistant,
    setup: Setup,
    services: Switches,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Decision 29: the AC's power cut, back a minute later: it starts after the pause."""
    seconds = _seconds(hass, freezer)
    await _relay_powers_the_switch(hass, on=True)
    await setup(_thermostat())
    await _heat(hass)
    hass.states.async_set(POWER, "1000")  # the AC runs
    await seconds(60)
    assert _reads_on(hass)

    hass.states.async_set(RELAY, STATE_OFF)
    hass.states.async_set(POWER, "0")
    off_at = None
    while off_at is None:  # its switch off by its 0 W
        await seconds(10)
        if not _reads_on(hass):
            off_at = dt_util.utcnow()
    await seconds(60)
    hass.states.async_set(RELAY, STATE_ON)
    starts = len(services.heat)
    while dt_util.utcnow() < off_at + timedelta(minutes=5) - timedelta(seconds=10):
        await seconds(10)
        assert len(services.heat) == starts  # in its pause
    await seconds(80)  # the pause over, the next cycle
    assert len(services.heat) == starts + 1


async def test_a_power_glitch_shorter_than_the_tolerance_waits_for_the_pause(
    hass: HomeAssistant,
    setup: Setup,
    services: Switches,
    freezer: FrozenDateTimeFactory,
) -> None:
    """J1: the AC's power cut and back within the tolerance: no command until the pause ends."""
    seconds = _seconds(hass, freezer)
    await _relay_powers_the_switch(hass, on=True)
    await setup(_thermostat())
    await _heat(hass)
    hass.states.async_set(POWER, "1000")  # the AC runs
    await seconds(60)
    assert _reads_on(hass)
    starts, offs = len(services.heat), len(services.off)

    hass.states.async_set(RELAY, STATE_OFF)
    hass.states.async_set(POWER, "0")  # the AC does not start by itself again
    for _ in range(12):  # its switch off by its 0 W, within 2 minutes
        await seconds(10)
        if not _reads_on(hass):
            break
    assert not _reads_on(hass)
    off_at = dt_util.utcnow()
    await seconds(20)
    hass.states.async_set(RELAY, STATE_ON)  # back within the tolerance
    while dt_util.utcnow() < off_at + timedelta(minutes=5) - timedelta(seconds=10):
        await seconds(10)
        assert len(services.heat) == starts  # in its pause, no "on"
    assert len(services.off) == offs  # and no "off"
    await seconds(80)  # the pause over, the next cycle
    assert len(services.heat) == starts + 1


async def test_a_change_of_attributes_runs_no_cycle(
    hass: HomeAssistant, setup: Setup
) -> None:
    """I6, J6: the attributes of the switch or its relay change: no cycle."""
    await _relay_powers_the_switch(hass, on=True)
    entry = await setup(_thermostat())
    coordinator = hass.data[DOMAIN][entry.entry_id]
    with patch.object(coordinator, "_cycle", wraps=coordinator._cycle) as cycle:
        switch = hass.states.get(SWITCH)
        hass.states.async_set(SWITCH, switch.state, {"note": "changed"})
        hass.states.async_set(RELAY, STATE_ON, {"note": "changed"})
        await hass.async_block_till_done()
        assert cycle.call_count == 0

        hass.states.async_set(RELAY, STATE_OFF)  # its state: a cycle
        await hass.async_block_till_done()
        assert cycle.call_count == 1


async def test_no_power_is_no_fault(
    hass: HomeAssistant,
    setup: Setup,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Decision 28: "No power" after the tolerance, below no temperature, no warning."""
    seconds = _seconds(hass, freezer)
    await _relay_powers_the_switch(hass, on=False)
    await setup(_thermostat())
    await _heat(hass)
    await seconds(40)
    assert _control_state(hass).state == "normal"  # within the tolerance
    await seconds(40)
    assert _control_state(hass).state == "no_power"
    assert not [
        r
        for r in caplog.records
        if r.levelname == "WARNING" and "bestiarium_climate" in r.name
    ]

    hass.states.async_set("sensor.temp", STATE_UNAVAILABLE)
    await seconds(80)
    assert _control_state(hass).state == "no_temperature"


async def test_not_responding_goes_before_no_power(
    hass: HomeAssistant, setup: Setup, hass_storage: dict
) -> None:
    """Decision 28: a heater "Not responding" whose power is cut shows the problem."""
    hass_storage["bestiarium_climate.thermostats"] = {
        "version": 1,
        "minor_version": 2,
        "data": {
            "Heater": {
                "expected_on": False,
                "expected_changed_at": dt_util.utcnow().isoformat(),
                "series": {},
                "unresponsive": True,
                "deferred_until": None,
            }
        },
    }
    await _relay_powers_the_switch(hass, on=False)
    await setup(_thermostat())
    await _heat(hass)
    for minute in range(1, 4):
        _later(hass, minute * 60)
        await hass.async_block_till_done()

    assert _control_state(hass).state == "unresponsive"


async def test_no_power_while_the_thermostat_is_off_is_normal(
    hass: HomeAssistant, setup: Setup, freezer: FrozenDateTimeFactory
) -> None:
    """Decision 32: the thermostat off, its power off: "Normal"; heating: "No power"."""
    seconds = _seconds(hass, freezer)
    await _relay_powers_the_switch(hass, on=False)
    hass.states.async_set("sensor.temp", "15")
    await setup(_thermostat())
    await seconds(120)
    assert _control_state(hass).state == "normal"

    await _heat(hass)
    await seconds(80)
    assert _control_state(hass).state == "no_power"


async def test_the_freed_power_is_the_measured_one(
    hass: HomeAssistant, setup: Setup
) -> None:
    """H3: a heater frees what its power sensor reads, not its expected power."""
    hass.states.async_set("sensor.temp", "15")
    entry = await setup(_thermostat())
    coordinator = hass.data[DOMAIN][entry.entry_id]
    control = coordinator.controls["Heater"]
    hass.states.async_set(POWER, "300")  # an air conditioner idling

    assert coordinator._measured_power(control) == 300


async def test_ha_refuses_a_script_already_on_the_script_stack(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """I5: HA's recursion guard, as climate relies on it (script_stack_cv)."""
    script = Script(
        hass, [{"action": "test.off"}], "Off", DOMAIN, script_mode=SCRIPT_MODE_RESTART
    )
    token = script_stack_cv.set([script.unique_id])
    try:
        await script.async_run(context=None)
    finally:
        script_stack_cv.reset(token)

    assert "Disallowed recursion detected" in caplog.text


async def test_a_cycle_asked_inside_a_script_carries_no_script_stack(
    hass: HomeAssistant,
    setup: Setup,
    services: Switches,
    freezer: FrozenDateTimeFactory,
) -> None:
    """I5, J6: A's "off" (a script) turns B's thermostat off: B's "off" has no stack."""
    stacks: list[list[str]] = []
    in_script = Script(hass, [{"action": "test.none"}], "A off", DOMAIN)

    async def a_off() -> None:
        token = script_stack_cv.set([in_script.unique_id])
        try:
            await hass.services.async_call(
                "climate",
                "set_hvac_mode",
                {"entity_id": "climate.second", "hvac_mode": "off"},
                blocking=True,
            )
        finally:
            script_stack_cv.reset(token)

    async def b_off() -> None:
        stacks.append(list(script_stack_cv.get() or []))

    hass.states.async_set(POWER_B, "1000")
    hass.states.async_set("sensor.temp", "15")
    await setup(_thermostat(), _second_thermostat(), power="1000")
    for name in ("climate.heater", "climate.second"):
        await _heat(hass, name)
    freezer.tick(timedelta(minutes=2))  # the windows of the first commands over
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    services.before = {SWITCH: a_off, SWITCH_B: b_off}

    await hass.services.async_call(
        "climate",
        "set_hvac_mode",
        {"entity_id": "climate.heater", "hvac_mode": "off"},
        blocking=True,
    )
    await hass.async_block_till_done()

    assert stacks == [[]]


@pytest.mark.parametrize(
    ("old", "key"),
    [
        (SWITCH, "target_switch"),
        ("sensor.temp", "temperature_sensor"),
        (POWER, "power_entity"),
    ],
)
async def test_a_renamed_entity_is_followed(
    hass: HomeAssistant, setup: Setup, old: str, key: str
) -> None:
    """A7: a rename is written into the subentry; the entry reloads and works."""
    registry = er.async_get(hass)
    domain, object_id = old.split(".")
    registry.async_get_or_create(
        domain, "test", object_id, suggested_object_id=object_id
    )
    entry = await setup(_thermostat())
    await _heat(hass)

    new = f"{old}_renamed"
    state = hass.states.get(old)
    registry.async_update_entity(old, new_entity_id=new)
    # The renamed entity's own integration shows it under the new id
    hass.states.async_set(new, state.state, state.attributes)
    await hass.async_block_till_done()

    assert entry.subentries["Heater"].data[key] == new
    assert entry.state is ConfigEntryState.LOADED
    assert _control_state(hass).state == "normal"
