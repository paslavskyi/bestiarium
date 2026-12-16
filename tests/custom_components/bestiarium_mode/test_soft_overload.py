"""
The soft overload (DEV-025 part B).

Limit 5000 W, margin 150 W (down below 4850 W), soft limit 110 % = 5500 W,
longest soft overload 30 s, hold 30 s: the defaults.
"""

# ruff: noqa: S101

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.bestiarium_mode.const import (
    CONF_SOFT_OVERLOAD,
    DOMAIN,
    SERVICE_TRIGGER_OVERLOAD,
)
from custom_components.bestiarium_mode.zones import Zone

from .test_zones import Grid

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

SWITCH = "switch.soft_overload"


@pytest.fixture
def grid(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> Grid:
    """Return the grid of a test."""
    return Grid(hass, freezer)


async def switch(hass: HomeAssistant, *, on: bool) -> None:
    """Turn the switch "Soft overload" on or off."""
    await hass.services.async_call(
        "switch",
        "turn_on" if on else "turn_off",
        {"entity_id": SWITCH},
        blocking=True,
    )
    await hass.async_block_till_done()


async def soft(hass: HomeAssistant, grid: Grid, watts: str = "4000") -> None:
    """Set up the entry at a load and turn the switch on."""
    await grid.setup(watts)
    await switch(hass, on=True)


async def test_off_at_first_the_limit_is_an_overload(
    hass: HomeAssistant, grid: Grid
) -> None:
    """The switch is off at first: the limit is an overload at once."""
    await grid.setup("4000")
    assert hass.states.get(SWITCH).state == STATE_OFF
    await grid.load("5000")
    assert grid.zone is Zone.OVERLOAD


async def test_the_limit_stays_red_then_an_overload(
    hass: HomeAssistant, grid: Grid
) -> None:
    """At the limit: red; after 30 s at the limit or more, an overload."""
    await soft(hass, grid)
    await grid.load("5200")
    assert grid.zone is Zone.RED
    await grid.tick(29)
    assert grid.zone is Zone.RED
    await grid.tick(2)
    assert grid.zones == [Zone.RED, Zone.OVERLOAD]


async def test_the_soft_limit_is_an_overload_at_once(
    hass: HomeAssistant, grid: Grid
) -> None:
    """At 110 % of the limit: an overload at once, during the episode too."""
    await soft(hass, grid)
    await grid.load("5500")
    assert grid.zone is Zone.OVERLOAD

    await grid.load("4000")
    await grid.load("5200")
    await grid.tick(10)
    assert grid.zone is Zone.RED
    await grid.load("5600")
    assert grid.zone is Zone.OVERLOAD


async def test_within_the_margin_the_time_goes_on(
    hass: HomeAssistant, grid: Grid
) -> None:
    """A dip to 4900 W (above the limit minus the margin) does not count again."""
    await soft(hass, grid)
    await grid.load("5200")
    await grid.tick(20)
    await grid.load("4900")
    await grid.tick(5)
    await grid.load("5100")
    assert grid.zone is Zone.RED
    await grid.tick(6)
    assert grid.zone is Zone.OVERLOAD


async def test_below_the_margin_the_episode_ends(
    hass: HomeAssistant, grid: Grid
) -> None:
    """Below 4850 W the episode ends; at the limit again, 30 s again."""
    await soft(hass, grid)
    await grid.load("5200")
    await grid.tick(20)
    await grid.load("4800")
    await grid.load("5200")
    await grid.tick(20)
    assert grid.zone is Zone.RED
    await grid.tick(11)
    assert grid.zone is Zone.OVERLOAD


async def test_a_limit_change_keeps_the_start(hass: HomeAssistant, grid: Grid) -> None:
    """The limit to 5100 W during the episode: the 30 s still count from 5200 W."""
    await soft(hass, grid)
    await grid.load("5200")
    await grid.tick(20)
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": "number.power_load_limit", "value": 5100},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert grid.zone is Zone.RED
    await grid.tick(11)
    assert grid.zone is Zone.OVERLOAD


async def test_the_time_ran_out_below_the_limit(
    hass: HomeAssistant, grid: Grid
) -> None:
    """The time runs out at 4900 W: red; at the limit again, an overload at once."""
    await soft(hass, grid)
    await grid.load("5200")
    await grid.load("4900")
    await grid.tick(31)
    assert grid.zone is Zone.RED
    await grid.load("5000")
    assert grid.zone is Zone.OVERLOAD


async def test_an_overload_is_not_softened(hass: HomeAssistant, grid: Grid) -> None:
    """An overload stays one until below the limit minus the margin."""
    await soft(hass, grid)
    await grid.load("5600")
    await grid.load("5200")
    assert grid.zone is Zone.OVERLOAD
    await grid.load("4800")
    assert grid.zone is Zone.RED
    await grid.load("5200")
    assert grid.zone is Zone.RED


async def test_the_action_makes_a_soft_overload_hard(
    hass: HomeAssistant, grid: Grid
) -> None:
    """The relay's signal at a soft overload: an overload at once."""
    await soft(hass, grid)
    await grid.load("5200")
    await hass.services.async_call(
        DOMAIN, SERVICE_TRIGGER_OVERLOAD, {"source": "the relay"}, blocking=True
    )
    await hass.async_block_till_done()
    assert grid.zone is Zone.OVERLOAD


async def test_the_hold_is_the_same_with_the_switch_on(
    hass: HomeAssistant, grid: Grid
) -> None:
    """
    Scenario 5: the rows of DEV-017 as without the switch.

    The action at 1000 W holds the overload against the meter; a reading at
    the limit ends the hold and the zone stays an overload, not red; below
    the limit minus the margin it falls by the usual rules.
    """
    await soft(hass, grid, "1000")
    await hass.services.async_call(
        DOMAIN, SERVICE_TRIGGER_OVERLOAD, {"source": "the relay"}, blocking=True
    )
    await hass.async_block_till_done()
    assert grid.zone is Zone.OVERLOAD
    assert grid.entry.runtime_data.awaiting_meter
    await grid.load("4000")
    assert grid.zone is Zone.OVERLOAD
    await grid.load("5200")
    assert grid.zone is Zone.OVERLOAD
    assert not grid.entry.runtime_data.awaiting_meter
    await grid.load("4000")
    assert grid.zone is Zone.YELLOW


async def test_off_during_the_episode_an_overload_at_once(
    hass: HomeAssistant, grid: Grid
) -> None:
    """Turned off at a soft overload: an overload at once, straight from red."""
    await soft(hass, grid)
    await grid.load("5200")
    await switch(hass, on=False)
    assert grid.zones == [Zone.RED, Zone.OVERLOAD]


async def test_the_switch_reloads_nothing(hass: HomeAssistant, grid: Grid) -> None:
    """
    Condition 1 of the plan's review: the switch keeps the hold and the zone.

    No reload: the same tracker, the hold and its awaiting of the meter, the
    overload; the zone changes on no other line.
    """
    await grid.setup("1000")
    tracker = grid.entry.runtime_data
    await hass.services.async_call(
        DOMAIN, SERVICE_TRIGGER_OVERLOAD, {"source": "the relay"}, blocking=True
    )
    await hass.async_block_till_done()
    await grid.tick(10)

    await switch(hass, on=True)
    await switch(hass, on=False)
    await switch(hass, on=True)

    assert grid.entry.runtime_data is tracker
    assert tracker.awaiting_meter
    assert grid.zone is Zone.OVERLOAD
    await grid.load("1000")
    assert grid.zone is Zone.OVERLOAD  # the hold
    await grid.tick(21)
    assert grid.zone is Zone.PAUSE
    assert Zone.NO_DATA not in grid.zones


async def test_the_switch_keeps_the_episode(hass: HomeAssistant, grid: Grid) -> None:
    """
    Off and on again below the limit: the episode's time goes on.

    At 4900 W the switch changes no zone, and the 30 s count from 5200 W.
    """
    await soft(hass, grid)
    await grid.load("5200")
    await grid.load("4900")
    await grid.tick(10)
    await switch(hass, on=False)
    await switch(hass, on=True)
    await grid.tick(10)
    await grid.load("5200")
    assert grid.zones == [Zone.RED]
    await grid.tick(11)
    assert grid.zone is Zone.OVERLOAD


async def test_the_switch_keeps_its_value_over_a_reload(
    hass: HomeAssistant, grid: Grid
) -> None:
    """The value lives in the entry's data: a restart keeps it."""
    await soft(hass, grid)
    assert grid.entry.data[CONF_SOFT_OVERLOAD] is True
    assert await hass.config_entries.async_reload(grid.entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == STATE_ON
    await grid.load("5200")
    assert grid.entry.runtime_data.zone is Zone.RED


async def test_a_disabled_switch_is_off(hass: HomeAssistant, grid: Grid) -> None:
    """A disabled switch allows no soft overload, whatever its value."""
    await soft(hass, grid)
    er.async_get(hass).async_update_entity(
        SWITCH, disabled_by=er.RegistryEntryDisabler.USER
    )
    await hass.async_block_till_done()
    await grid.load("5200")
    assert grid.entry.runtime_data.zone is Zone.OVERLOAD


async def test_no_switch_without_load_limits(hass: HomeAssistant) -> None:
    """Without the AC load limits there is no zone and no switch."""
    entry = MockConfigEntry(domain=DOMAIN, data={"options": [{"name": "Eco"}]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH) is None
