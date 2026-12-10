"""
The start time of an air conditioner thermostat (DEV-023, FR-040).

An "on" waits for its answer for the start time of the mode it was sent in
(heating 120 s, cooling 60 s by default), counted from the end of the command:
a start under way is not turned out by the zones as one that does not heat,
and the next attempt goes after it. The fake units (test_ac_thermostat.py) are
deaf: a command is recorded and the test shows the power itself.
"""

# ruff: noqa: S101

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from homeassistant.util import dt as dt_util

from custom_components.bestiarium_climate.const import DOMAIN

from .test_ac_thermostat import HEAT_22, OFF, Units, units

if TYPE_CHECKING:
    from custom_components.bestiarium_climate.control import ThermostatControl

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

__all__ = ["units"]

# An air conditioner that takes a minute to show 70 W, of which it draws 27-44 W
HIGH_THRESHOLD = {"min_power": 70.0}
COOL_20 = ("set_temperature", {"hvac_mode": "cool", "temperature": 20})


def _ons(units: Units, unit: str = "ac_1") -> int:
    """Return how many "on"s the unit was sent."""
    return sum(
        1 for frame in units.frames(unit) if frame != OFF and frame[0] != "set_fan_mode"
    )


def _control(units: Units, unit: str = "ac_1") -> ThermostatControl:
    return units.hass.data[DOMAIN][units.entry.entry_id].controls[unit]


async def _until_second_on(units: Units, unit: str = "ac_1") -> int:
    """Return the seconds from the first "on" until the second one is sent."""
    waited = 0
    while _ons(units, unit) < 2:
        await units.tick(5, step=5)
        waited += 5
        assert waited < 20 * 60, "no second on"
    return waited


async def test_heating_waits_two_minutes_for_the_answer(units: Units) -> None:
    """The default start time of heating: the second "on" no sooner than 120 s."""
    units.deaf.add("ac_1")
    await units.setup()
    assert units.frames("ac_1") == [HEAT_22]
    waited = await _until_second_on(units)
    # The setup let 15 s pass after the first one
    assert 120 <= waited + 15 < 130 + 60


async def test_cooling_waits_one_minute_for_the_answer(units: Units) -> None:
    """The default start time of cooling: 60 s, the mode of the command."""
    units.deaf.add("ac_1")
    await units.setup(room="26", cooling=True)
    assert units.frames("ac_1") == [COOL_20]
    waited = await _until_second_on(units)
    assert 60 <= waited + 15 < 120


async def test_the_start_time_is_the_settings_of_the_mode(units: Units) -> None:
    """Changed on the thermostat, it is the time of that mode only."""
    units.deaf.add("ac_1")
    await units.setup(subentry={"start_time_heat_seconds": 200})
    heating = await _until_second_on(units)
    assert heating + 15 >= 200


async def test_an_old_subentry_has_the_default_times(units: Units) -> None:
    """Data of an entry from before the change: no keys, the defaults."""
    units.deaf.add("ac_1")
    await units.setup()
    times = _control(units)._start_times
    assert times["heat"].total_seconds() == 120
    assert times["cool"].total_seconds() == 60


async def test_a_slow_start_in_a_changing_zone_is_not_turned_out(units: Units) -> None:
    """
    The unit wakes for 50 s, the zone turns yellow 2 s after its start.

    The zone changes meanwhile; the unit stays, and the power comes.
    """
    units.deaf.add("ac_1")
    await units.setup(zones=True, subentry=HIGH_THRESHOLD)
    assert units.frames("ac_1") == [HEAT_22]
    # What the sensor shows moves (2 W, then 27-44 W); the switch, read by the
    # power of 70 W, does not change: the start goes on
    await units.power("ac_1", 2)
    await units.tick(2, step=2)
    units.zone("yellow")
    await units.tick(5, step=5)
    for power, zone in (
        (27, "yellow"),
        (44, "green"),
        (36, "yellow"),
        (40, "yellow"),
        (44, "green"),
        (41, "yellow"),
        (40, "yellow"),
        (44, "yellow"),
    ):
        units.zone(zone)
        await units.power("ac_1", power)
        await units.tick(10, step=5)
    assert OFF not in units.frames("ac_1")
    assert _control(units).expected_on
    assert _control(units).starting(dt_util.utcnow())
    # Then the unit runs
    units.zone("yellow")
    await units.power("ac_1", 174)
    await units.tick(15, step=5)
    await units.power("ac_1", 338)
    await units.tick(30, step=5)
    assert OFF not in units.frames("ac_1")
    assert units.running() == {"ac_1"}
    assert units.state("ac_1") == "normal"


async def test_a_start_that_never_comes_ends_with_the_time(units: Units) -> None:
    """
    No power within the start time: no start, and yellow turns it out (B1).

    Before the time is over it stays (see above); after, it is a heater that
    does not heat, which yellow does not want, and the next attempt waits for
    green as before.
    """
    units.deaf.add("ac_1")
    await units.setup(zones=True, subentry=HIGH_THRESHOLD)
    units.zone("yellow")
    await units.tick(100, step=5)
    assert _control(units).expected_on
    await units.tick(60, step=5)
    assert not _control(units).expected_on
    assert _ons(units) == 1
    # Green again: after the pause, the next attempt, as before
    units.zone("green")
    await units.tick(6 * 60, step=5)
    assert _ons(units) == 2


async def test_the_next_start_waits_for_the_start_under_way(units: Units) -> None:
    """In green one starts at a time: the second unit waits for the first one's time."""
    units.deaf.update({"ac_1", "ac_2"})
    await units.setup(capacity=2, units=("ac_1", "ac_2"), zones=True)
    started = [u for u in ("ac_1", "ac_2") if units.frames(u)]
    assert len(started) == 1
    waiting = "ac_2" if started == ["ac_1"] else "ac_1"
    await units.tick(100, step=5)
    assert units.frames(waiting) == []
    assert len(units.running()) <= 2
    await units.tick(60, step=5)
    assert units.frames(waiting)


async def test_the_red_zone_turns_out_a_start_under_way(units: Units) -> None:
    """Red and the overload work as before: the start under way goes (FR-029)."""
    units.deaf.add("ac_1")
    await units.setup(zones=True)
    assert _control(units).expected_on
    units.zone("red")
    await units.tick(15, step=5)
    assert not _control(units).expected_on
    assert OFF in units.frames("ac_1")


async def test_a_unit_that_runs_ends_the_wait(units: Units) -> None:
    """Power over the threshold is the answer: the series closes, no second "on"."""
    units.deaf.add("ac_1")
    await units.setup(subentry=HIGH_THRESHOLD)
    await units.change_past_the_thermostat("ac_1", "heat", temperature=22)
    await units.tick(5 * 60, step=5)
    assert _ons(units) == 1
    assert units.state("ac_1") == "normal"
