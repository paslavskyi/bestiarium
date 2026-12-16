"""
The second queue of an overload, step by step on fresh readings (DEV-025).

The real zones of bestiarium_mode and the real balancer, on a virtual clock. The
meter shows the home's base load plus what the devices whose relays are on draw,
and reports every `period` seconds, unchanged or not; a scripted reading resets
its phase. The relays answer at once unless a test holds them.
"""

# The seconds of the shutdown are what the tests assert
# ruff: noqa: S101, PLR2004

import asyncio
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import Event, HomeAssistant, ServiceCall, callback
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.bestiarium_devices.const import (
    CONF_DEFAULT_PRIORITY,
    CONF_DEVICE_NAME,
    CONF_DEVICE_TYPE,
    CONF_LOAD_PRIORITIES,
    CONF_OVERLOAD_FIRST_QUEUE,
    CONF_POWER_SENSOR_ENTITY_ID,
    CONF_SWITCH_ENTITY_ID,
    DEVICE_TYPE_VIRTUAL,
    DOMAIN,
    EVENT_OVERLOAD_CLEARED,
    EVENT_OVERLOAD_FIRST_QUEUE,
    EVENT_OVERLOAD_SECOND_QUEUE,
    LOAD_PRIORITY_ALWAYS_ON,
)
from custom_components.bestiarium_devices.shedding import ShedStep
from custom_components.bestiarium_mode.const import DOMAIN as MODE_DOMAIN

from .conftest import started_coordinator

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

POWER = "sensor.power_meter"
_REAL_SLEEP = asyncio.sleep
# Limit 5000 W, margin 3 %: a reading below 4850 W ends the overload
LIMIT_W = 5000


@dataclass
class Device:
    """A device of the home: what it draws and what its own sensor shows."""

    name: str
    priority: int
    watts: float
    first: bool = False
    shows: str | None = None  # the sensor's reading when it is not `watts`


class Home:
    """A home on the virtual clock with a meter that reports every `period` s."""

    def __init__(
        self, hass: HomeAssistant, freezer: FrozenDateTimeFactory, period: int | None
    ) -> None:
        """Keep the clock at second 0; no `period`: the meter falls silent."""
        self.hass = hass
        self.freezer = freezer
        self.period = period
        self.second = 0
        self.base = 0.0
        self.devices: dict[str, Device] = {}
        self.script: dict[int, Callable[[], None]] = {}
        self.events: list[tuple[str, int, dict[str, Any]]] = []
        self.commands: list[tuple[str, int]] = []
        self.held: set[str] = set()
        self._next_reading: int | None = None

    def switch(self, name: str) -> str:
        """Return the relay of a device."""
        return f"switch.{name}"

    def load(self) -> float:
        """Return what the home draws now."""
        return self.base + sum(
            device.watts
            for device in self.devices.values()
            if self.hass.states.get(self.switch(device.name)).state == STATE_ON
        )

    def read(self) -> None:
        """Report the meter's reading; the next one comes a period later."""
        self.hass.states.async_set(POWER, str(self.load()))
        self._next_reading = (
            self.second + self.period if self.period is not None else None
        )

    async def sleep(self, seconds: float) -> None:
        """Move the clock instead of waiting; the meter and script run on time."""
        for _ in range(int(seconds)):
            await self._settle()
            self.second += 1
            self.freezer.tick(timedelta(seconds=1))
            if self.second == self._next_reading:
                self.read()
            if step := self.script.pop(self.second, None):
                step()
            async_fire_time_changed(self.hass)
        await self._settle()

    @staticmethod
    async def _settle() -> None:
        """Let what the loop has to do at this second run."""
        for _ in range(5):
            await _REAL_SLEEP(0)

    async def overload(self) -> None:
        """Let the meter show the load and the whole shutdown run."""
        self.read()
        await self.hass.async_block_till_done()

    def seen(self, event_type: str) -> list[int]:
        """Return the seconds of an event."""
        return [second for kind, second, _data in self.events if kind == event_type]

    def data(self, event_type: str) -> dict[str, Any]:
        """Return the data of the only event of a type."""
        (data,) = [data for kind, _second, data in self.events if kind == event_type]
        return data

    def off(self) -> list[str]:
        """Return the devices that got the command, in order."""
        return [name for name, _second in self.commands]

    def off_at(self, name: str) -> int:
        """Return the second a device got the command."""
        (second,) = [second for got, second in self.commands if got == name]
        return second


async def _set_up(home: Home, devices: list[Device]) -> None:
    """Set up Bestiarium Mode and the devices; the load normal."""
    hass = home.hass
    hass.states.async_set(POWER, "1000")
    MockConfigEntry(
        domain=MODE_DOMAIN,
        data={
            "options": [{"name": "Grid on"}],
            "ac_load_limits": {
                "ac_power_sensor": POWER,
                "ac_load_limit_w": LIMIT_W,
                "ac_yellow_zone_percent": 75,
                "ac_red_zone_percent": 90,
            },
        },
    ).add_to_hass(hass)
    for entry in hass.config_entries.async_entries(MODE_DOMAIN):
        assert await hass.config_entries.async_setup(entry.entry_id)
    for device in devices:
        home.devices[device.name] = device
        MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_DEVICE_TYPE: DEVICE_TYPE_VIRTUAL,
                CONF_DEVICE_NAME: device.name,
                CONF_SWITCH_ENTITY_ID: home.switch(device.name),
                CONF_POWER_SENSOR_ENTITY_ID: f"sensor.{device.name}_power",
                CONF_LOAD_PRIORITIES: {CONF_DEFAULT_PRIORITY: device.priority},
                CONF_OVERLOAD_FIRST_QUEUE: device.first,
            },
        ).add_to_hass(hass)
        hass.states.async_set(home.switch(device.name), STATE_ON)
        hass.states.async_set(
            f"sensor.{device.name}_power",
            device.shows if device.shows is not None else str(device.watts),
        )

    async def turn_off(call: ServiceCall) -> None:
        name = call.data["entity_id"].removeprefix("switch.")
        home.commands.append((name, home.second))
        if call.data["entity_id"] not in home.held:
            hass.states.async_set(call.data["entity_id"], STATE_OFF)
            hass.states.async_set(f"sensor.{name}_power", "0")

    hass.services.async_register("switch", "turn_off", turn_off)

    @callback
    def seen(event: Event) -> None:
        home.events.append((event.event_type, home.second, dict(event.data)))

    for event_type in (
        EVENT_OVERLOAD_FIRST_QUEUE,
        EVENT_OVERLOAD_SECOND_QUEUE,
        EVENT_OVERLOAD_CLEARED,
    ):
        hass.bus.async_listen(event_type, seen)


@pytest.fixture
async def make_home(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> AsyncGenerator[Callable[..., Any]]:
    """Return a maker of the test's home; the balancer stops after the test."""
    homes: list[Home] = []

    async def make(period: int | None, base: float, devices: list[Device]) -> Home:
        home = Home(hass, freezer, period)
        home.base = base
        homes.append(home)
        await _set_up(home, devices)
        coordinators.append(await started_coordinator(hass))
        await hass.async_block_till_done()
        return home

    async def sleep(seconds: float) -> None:
        await homes[0].sleep(seconds)

    coordinators = []
    with patch("custom_components.bestiarium_devices.overload.asyncio.sleep", sleep):
        yield make
    for coordinator in coordinators:
        await coordinator.async_stop()


FLOOR = Device("floor", 200, 200, first=True)


@pytest.mark.parametrize(("period", "reading", "cleared"), [(1, 1, 5), (15, 12, 12)])
async def test_the_first_queue_was_enough(
    make_home: Callable[..., Any], period: int, reading: int, cleared: int
) -> None:
    """Scenario 7: the meter shows the first queue helped: cleared, the rest on."""
    home = await make_home(
        period,
        600,
        [Device("boiler", 200, 4200, first=True), Device("kitchen", 6000, 400)],
    )
    home.script[reading] = home.read

    await home.overload()

    assert home.seen(EVENT_OVERLOAD_FIRST_QUEUE) == [0]
    assert home.seen(EVENT_OVERLOAD_CLEARED) == [cleared]
    assert home.data(EVENT_OVERLOAD_CLEARED)["cleared_after"] == "wait_period"
    assert home.seen(EVENT_OVERLOAD_SECOND_QUEUE) == []
    assert home.off() == ["boiler"]


@pytest.mark.parametrize("period", [None, 60])
async def test_a_silent_meter_the_rest_off_at_the_end_of_the_hold(
    make_home: Callable[..., Any], period: int | None
) -> None:
    """Scenarios 8, 14: no fresh reading in 30 s: whatever is left goes off."""
    home = await make_home(
        period, 4000, [FLOOR, Device("socket", 500, 0), Device("kitchen", 6000, 1800)]
    )

    await home.overload()

    assert home.seen(EVENT_OVERLOAD_SECOND_QUEUE) == [30]
    assert home.off() == ["floor", "socket", "kitchen"]
    data = home.data(EVENT_OVERLOAD_SECOND_QUEUE)
    assert data["second_queue_count"] == 2
    assert data["device_names"] == ["socket", "kitchen"]


@pytest.mark.parametrize(("period", "step", "decided"), [(1, 5, 6), (15, 15, 30)])
async def test_the_least_important_device_that_covers_the_excess(
    make_home: Callable[..., Any], period: int, step: int, decided: int
) -> None:
    """
    Scenario 12: 5400 W at 5000 W: 550 W to cover.

    The socket at 0 W is skipped; the boiler covers it; the next reading is
    below: the kitchen stays on, the event names the boiler alone.
    """
    home = await make_home(
        period,
        3400,
        [
            FLOOR,
            Device("socket", 500, 0),
            Device("boiler", 1000, 1200),
            Device("kitchen", 6000, 800),
        ],
    )

    await home.overload()

    assert home.off() == ["floor", "boiler"]
    assert home.off_at("boiler") == step
    assert home.seen(EVENT_OVERLOAD_SECOND_QUEUE) == [decided]
    data = home.data(EVENT_OVERLOAD_SECOND_QUEUE)
    assert data["first_queue_count"] == 1
    assert data["second_queue_count"] == 1
    assert data["device_names"] == ["boiler"]
    assert home.seen(EVENT_OVERLOAD_CLEARED) == []


async def test_more_devices_in_a_step_when_one_does_not_cover(
    make_home: Callable[..., Any],
) -> None:
    """950 W to cover: two of 800 W go in one step."""
    home = await make_home(
        1,
        4000,
        [
            FLOOR,
            Device("washer", 1000, 800),
            Device("dryer", 1500, 800),
            Device("kitchen", 6000, 200),
        ],
    )

    await home.overload()

    assert home.off() == ["floor", "washer", "dryer"]
    assert home.off_at("washer") == home.off_at("dryer") == 5


async def test_steps_go_on_while_a_reading_shows_the_overload(
    make_home: Callable[..., Any],
) -> None:
    """A device's sensor shows more than it frees: the next reading asks for more."""
    home = await make_home(
        1,
        4400,
        [
            FLOOR,
            Device("heater", 1000, 200, shows="1000"),
            Device("kitchen", 6000, 800),
        ],
    )

    await home.overload()

    assert home.off_at("heater") == 5
    assert home.off_at("kitchen") == 6
    assert home.seen(EVENT_OVERLOAD_SECOND_QUEUE) == [6]
    assert home.data(EVENT_OVERLOAD_SECOND_QUEUE)["device_names"] == [
        "heater",
        "kitchen",
    ]


async def test_an_air_conditioner_turned_off_by_command_is_not_cut(
    make_home: Callable[..., Any],
) -> None:
    """
    Scenario 13: the one at 5 W is skipped; the running one goes in its turn.

    The always-on device is not protected in the second queue, but it is last:
    1000 W to cover takes the kitchen and the running air conditioner only.
    """
    home = await make_home(
        1,
        1850,
        [
            FLOOR,
            Device("kitchen", 6000, 800),
            Device("ac_bedroom", 9000, 5),
            Device("ac_office", 9000, 1500),
            Device("fridge", LOAD_PRIORITY_ALWAYS_ON, 1000),
        ],
    )

    await home.overload()

    assert home.off() == ["floor", "kitchen", "ac_office"]
    assert home.seen(EVENT_OVERLOAD_SECOND_QUEUE) == [6]


async def test_the_always_on_device_goes_last_when_it_is_needed(
    make_home: Callable[..., Any],
) -> None:
    """Scenario 13: 3000 W to cover: the always-on device goes too, last."""
    home = await make_home(
        1,
        3850,
        [
            FLOOR,
            Device("kitchen", 6000, 800),
            Device("ac_bedroom", 9000, 5),
            Device("ac_office", 9000, 1500),
            Device("fridge", LOAD_PRIORITY_ALWAYS_ON, 1000),
        ],
    )

    await home.overload()

    assert home.off() == ["floor", "kitchen", "ac_office", "fridge"]


async def test_a_device_just_turned_on_on_a_slow_sensor_is_skipped(
    make_home: Callable[..., Any],
) -> None:
    """
    Its sensor still shows 0 W: skipped as idle, the next device goes instead.

    Accepted: that one frees power as well; a step after it takes more if needed.
    """
    home = await make_home(
        1,
        2600,
        [
            FLOOR,
            Device("kettle", 500, 2000, shows="0"),
            Device("boiler", 1000, 1000),
        ],
    )

    await home.overload()

    assert home.off() == ["floor", "boiler"]
    assert home.hass.states.get("switch.kettle").state == STATE_ON


async def test_the_first_queue_event_comes_before_any_step(
    make_home: Callable[..., Any],
) -> None:
    """The first queue is told at once, while the second is still undecided."""
    home = await make_home(
        1, 3600, [FLOOR, Device("boiler", 1000, 1000), Device("kitchen", 6000, 800)]
    )
    told: list[list[str]] = []

    @callback
    def first_queue(_event: Event) -> None:
        told.append(home.off())

    home.hass.bus.async_listen(EVENT_OVERLOAD_FIRST_QUEUE, first_queue)

    await home.overload()

    assert home.seen(EVENT_OVERLOAD_FIRST_QUEUE) == [0]
    assert told == [["floor"]]
    assert home.off_at("boiler") == 5


async def test_an_unchanged_reading_counts(make_home: Callable[..., Any]) -> None:
    """The meter reports the same 5400 W after the first queue: it is fresh."""
    home = await make_home(
        1, 4400, [Device("floor", 200, 0, first=True), Device("boiler", 1000, 1000)]
    )

    await home.overload()

    assert home.off_at("boiler") == 5


async def test_a_reading_before_the_relay_answered_does_not_count(
    make_home: Callable[..., Any],
) -> None:
    """The floor's relay answers on the 8th second: the step on the next reading."""
    home = await make_home(
        1, 3600, [FLOOR, Device("boiler", 1000, 1000), Device("kitchen", 6000, 800)]
    )
    home.held.add("switch.floor")

    def answer() -> None:
        home.hass.states.async_set("switch.floor", STATE_OFF)

    home.script[8] = answer

    await home.overload()

    assert home.off_at("boiler") == 9


async def test_a_relay_that_does_not_answer_holds_until_the_hold_ends(
    make_home: Callable[..., Any],
) -> None:
    """No answer: no step; at the end of the hold whatever is left goes off."""
    home = await make_home(
        1, 3600, [FLOOR, Device("boiler", 1000, 1000), Device("kitchen", 6000, 800)]
    )
    home.held.add("switch.floor")

    await home.overload()

    assert home.off_at("boiler") == home.off_at("kitchen") == 30
    assert home.seen(EVENT_OVERLOAD_SECOND_QUEUE) == [30]


async def test_a_relay_gone_unavailable_holds_no_longer(
    make_home: Callable[..., Any],
) -> None:
    """
    The floor's relay drops off on the 10th second: that second's reading decides.

    A relay gone has no answer to wait for: any reading after the command counts.
    """
    home = await make_home(
        1, 3600, [FLOOR, Device("boiler", 1000, 1000), Device("kitchen", 6000, 800)]
    )
    home.held.add("switch.floor")

    def gone() -> None:
        home.hass.states.async_set("switch.floor", STATE_UNAVAILABLE)

    home.script[10] = gone

    await home.overload()

    assert home.off_at("boiler") == 10


async def test_a_reading_in_the_second_of_the_command_is_not_fresh(
    hass: HomeAssistant,
) -> None:
    """The meter's reading must come after the command and every answer."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_SWITCH_ENTITY_ID: "switch.boiler",
            CONF_POWER_SENSOR_ENTITY_ID: "sensor.boiler_power",
        },
    )
    hass.states.async_set("switch.boiler", STATE_ON)
    hass.states.async_set(POWER, "5400")
    meter = hass.states.get(POWER)
    step = ShedStep(hass, [entry], meter.last_reported)
    hass.states.async_set("switch.boiler", STATE_OFF)

    assert step.reading_after(hass.states.get(POWER)) is None
