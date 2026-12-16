"""
The red zone turns off only what frees power, on a reading made after it (DEV-025).

The real Bestiarium Mode (red zone from 4250 W), the balancer and its 5 s step;
the grid meter reports only when a test says so.
"""

# ruff: noqa: S101

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant

from custom_components.bestiarium_devices.const import (
    EVENT_OVERLOAD_CLEARED,
    EVENT_OVERLOAD_FIRST_QUEUE,
    EVENT_OVERLOAD_SECOND_QUEUE,
)

from .conftest import FakeRelays
from .control_home import Home

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

SOCKET = "switch.socket"
BOILER = "switch.boiler"
KITCHEN = "switch.kitchen"


@pytest.fixture
def home(
    hass: HomeAssistant, relays: FakeRelays, freezer: FrozenDateTimeFactory
) -> Home:
    """Return the test home."""
    return Home(hass, relays, freezer)


async def test_a_device_below_the_idle_power_is_skipped(home: Home) -> None:
    """Scenario 9: a socket at 3 W frees nothing: the next device goes instead."""
    await home.mode("4400")
    await home.device(SOCKET, 1000, on=True, power="3")
    await home.device(BOILER, 2000, on=True, power="1000")

    await home.tick(5, step=5)

    assert home.commands(SOCKET) == []
    assert home.commands(BOILER) == ["turn_off"]


async def test_a_device_whose_sensor_shows_nothing_is_not_skipped(
    home: Home,
) -> None:
    """Scenario 9: without its own reading a device is taken to draw."""
    await home.mode("4400")
    await home.device(SOCKET, 1000, on=True, power=STATE_UNAVAILABLE)
    await home.device(BOILER, 2000, on=True, power="1000")

    await home.tick(5, step=5)

    assert home.commands(SOCKET) == ["turn_off"]
    assert home.commands(BOILER) == []


async def test_the_idle_power_comes_from_the_device_options(home: Home) -> None:
    """Scenario 9: at 30 W a socket is idle when its idle power is 50 W."""
    await home.mode("4400")
    await home.device(SOCKET, 1000, on=True, power="30", options={"idle_power_w": 50})
    await home.device(BOILER, 2000, on=True, power="30")

    await home.tick(5, step=5)

    assert home.commands(SOCKET) == []
    assert home.commands(BOILER) == ["turn_off"]


async def test_a_device_just_turned_on_on_a_slow_sensor_is_skipped(
    home: Home,
) -> None:
    """
    A sensor that has not yet seen the device start shows it idle.

    Accepted: another device goes instead, which frees power as well.
    """
    await home.mode("4400")
    await home.device(SOCKET, 1000, on=True, power="0")
    await home.device(BOILER, 2000, on=True, power="1000")

    await home.tick(5, step=5)

    assert home.commands(SOCKET) == []
    assert home.commands(BOILER) == ["turn_off"]


async def test_red_on_a_slow_meter_waits_for_its_reading(home: Home) -> None:
    """Scenario 10: one device per reading made after the relay answered."""
    await home.mode("4400")
    await home.device(SOCKET, 1000, on=True)
    await home.device(BOILER, 2000, on=True)
    await home.device(KITCHEN, 3000, on=True)

    await home.tick(5, step=5)
    assert home.commands(SOCKET) == ["turn_off"]

    await home.tick(10, step=5)
    assert home.commands(BOILER) == []

    home.load("4400")  # a 15 s meter reports the same load
    await home.tick(5, step=5)
    assert home.commands(BOILER) == ["turn_off"]

    await home.tick(10, step=5)
    assert home.commands(KITCHEN) == []


async def test_red_waits_for_a_reading_no_longer_than_its_hard_limit(
    home: Home,
) -> None:
    """A silent meter holds the next step 30 s from the command at most."""
    await home.mode("4400")
    await home.device(SOCKET, 1000, on=True)
    await home.device(BOILER, 2000, on=True)

    await home.tick(5, step=5)
    assert home.commands(SOCKET) == ["turn_off"]

    await home.tick(25, step=5)
    assert home.commands(BOILER) == []

    await home.tick(5, step=5)
    assert home.commands(BOILER) == ["turn_off"]


async def soft_overload(home: Home, load: str) -> None:
    """Turn Bestiarium Mode's soft overload on and report the load."""
    await home.hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.soft_overload"}, blocking=True
    )
    home.load(load)
    await home.hass.async_block_till_done()


async def test_at_the_limit_red_turns_off_what_covers_the_excess(home: Home) -> None:
    """
    A soft overload of 5300 W: 450 W to free (with the 150 W margin).

    The two least important 300 W devices go in one step, the third stays.
    """
    await home.mode("4400")
    await home.device(SOCKET, 1000, on=True, power="300")
    await home.device(BOILER, 2000, on=True, power="300")
    await home.device(KITCHEN, 3000, on=True, power="300")
    await soft_overload(home, "5300")

    await home.tick(5, step=5)

    assert home.commands(SOCKET) == ["turn_off"]
    assert home.commands(BOILER) == ["turn_off"]
    assert home.commands(KITCHEN) == []


async def test_after_a_covering_step_red_waits_for_a_reading(home: Home) -> None:
    """The next step waits for a reading made after both relays answered."""
    await home.mode("4400")
    await home.device(SOCKET, 1000, on=True, power="300")
    await home.device(BOILER, 2000, on=True, power="300")
    await home.device(KITCHEN, 3000, on=True, power="300")
    await soft_overload(home, "5300")

    await home.tick(5, step=5)
    await home.tick(10, step=5)
    assert home.commands(KITCHEN) == []

    home.load("4500")  # still red: the next step, one device below the limit
    await home.tick(5, step=5)
    assert home.commands(KITCHEN) == ["turn_off"]


async def test_a_soft_overload_is_no_overload(home: Home) -> None:
    """
    Scenario 1: 5300 W from the boiler; one step turns it off, the idle socket stays.

    No overload event: the zone is red, the overload shutdown never runs.
    """
    overload_events = []
    for event_type in (
        EVENT_OVERLOAD_FIRST_QUEUE,
        EVENT_OVERLOAD_SECOND_QUEUE,
        EVENT_OVERLOAD_CLEARED,
    ):
        home.hass.bus.async_listen(event_type, overload_events.append)
    await home.mode("4200")
    await home.device(SOCKET, 1000, on=True, power="0")
    await home.device(BOILER, 2000, on=True, power="1100")
    await soft_overload(home, "5300")

    await home.tick(5, step=5)
    assert home.commands(BOILER) == ["turn_off"]
    home.load("4200")  # what the boiler drew is gone
    await home.tick(30, step=5)

    assert home.commands(SOCKET) == []
    assert home.commands(BOILER) == ["turn_off"]
    assert overload_events == []
