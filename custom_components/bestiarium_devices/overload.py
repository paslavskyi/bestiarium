"""
The emergency shutdown of an overload (DEV-025).

The first queue goes off at once. The second goes step by step: on each reading
of the meter made after the last step's relays answered, the least important
devices that draw power, as many as cover the excess. All of it is decided
within the overload hold of bestiarium_mode: then whatever is left goes off.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from homeassistant.const import STATE_ON
from homeassistant.util import dt as dt_util

from custom_components.bestiarium_mode.contract import DEFAULT_OVERLOAD_HOLD_SECONDS

from .const import (
    CONF_OVERLOAD_FIRST_QUEUE,
    CONF_SWITCH_ENTITY_ID,
    EVENT_OVERLOAD_CLEARED,
    EVENT_OVERLOAD_FIRST_QUEUE,
    EVENT_OVERLOAD_SECOND_QUEUE,
    LOGGER,
    OVERLOAD_METER_POLL_SECONDS,
    OVERLOAD_WAIT_SECONDS,
    OverloadClearedData,
    OverloadFirstQueueData,
    OverloadSecondQueueData,
)
from .control import Direction
from .helpers import (
    get_current_priority,
    get_device_id_from_entry,
    get_device_name_from_entry,
    meter_state,
    mode_load_limits,
)
from .shedding import ShedStep, device_watts, draws_power, to_cover

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from custom_components.bestiarium_mode.contract import LoadLimits

    from .power_memory import PowerMemory
    from .strategies import Strategies
    from .zones import ZoneWatcher


class OverloadShutdown:
    """The two queues of an overload, one shutdown at a time."""

    def __init__(
        self,
        hass: HomeAssistant,
        strategies: Strategies,
        power_memory: PowerMemory,
        zones: ZoneWatcher,
    ) -> None:
        """Turn off the devices the strategies command."""
        self._hass = hass
        self._strategies = strategies
        self._power_memory = power_memory
        self._zones = zones
        self._running = False

    async def async_run(self) -> None:
        """
        Run the shutdown, one at a time.

        An overload that comes back during a shutdown is left to it: its second
        queue is still to be decided.
        """
        if self._running:
            LOGGER.debug("OVERLOAD: The shutdown is already running")
            return
        self._running = True
        try:
            await self._async_shutdown()
        finally:
            self._running = False

    async def _async_shutdown(self) -> None:
        LOGGER.warning("OVERLOAD: Executing two-step emergency shutdown")
        entries = [entry for entry, _control, _state in self._strategies.devices()]
        first_queue = [e for e in entries if e.data.get(CONF_OVERLOAD_FIRST_QUEUE)]
        second_queue = [e for e in entries if not e.data.get(CONF_OVERLOAD_FIRST_QUEUE)]

        if not first_queue:
            # No first queue: every device goes off at once
            n = len(await self._turn_off(entries))
            LOGGER.warning(
                "OVERLOAD: No first-queue devices; turned off all %d devices", n
            )
            return

        step = ShedStep(self._hass, first_queue, dt_util.utcnow())
        n1 = len(await self._turn_off(first_queue))
        LOGGER.warning("OVERLOAD: First queue shutdown complete - %d devices off", n1)

        overload_cleared = self._zones.overload_cleared()
        self._hass.bus.async_fire(
            EVENT_OVERLOAD_FIRST_QUEUE,
            OverloadFirstQueueData(
                devices_turned_off=n1,
                device_ids=[get_device_id_from_entry(e) for e in first_queue],
                device_names=[get_device_name_from_entry(e) for e in first_queue],
                overload_cleared=overload_cleared,
            ),
        )
        if overload_cleared:
            LOGGER.info(
                "OVERLOAD: Overload cleared after first queue; skipping second queue"
            )
            self._hass.bus.async_fire(
                EVENT_OVERLOAD_CLEARED,
                OverloadClearedData(cleared_after="first_queue", first_queue_count=n1),
            )
            return

        cleared, turned_off = await self._async_second_queue(second_queue, step)
        if cleared and not turned_off:
            LOGGER.info("OVERLOAD: Overload cleared during wait; skipping second queue")
            self._hass.bus.async_fire(
                EVENT_OVERLOAD_CLEARED,
                OverloadClearedData(cleared_after="wait_period", first_queue_count=n1),
            )
            return
        LOGGER.warning(
            "OVERLOAD: Two-step shutdown complete - first=%d second=%d",
            n1,
            len(turned_off),
        )
        self._hass.bus.async_fire(
            EVENT_OVERLOAD_SECOND_QUEUE,
            OverloadSecondQueueData(
                first_queue_count=n1,
                second_queue_count=len(turned_off),
                device_ids=[get_device_id_from_entry(e) for e in turned_off],
                device_names=[get_device_name_from_entry(e) for e in turned_off],
            ),
        )

    async def _async_second_queue(
        self, second_queue: list[ConfigEntry], step: ShedStep
    ) -> tuple[bool, list[ConfigEntry]]:
        """
        Turn off the second queue step by step; return (cleared, turned off).

        Not before 5 s; not while the action's overload awaits the meter
        (DEV-017). The hold is counted in the shutdown's own steps, from the
        first queue.
        """
        limits = mode_load_limits(self._hass)
        hold = limits.hold_seconds if limits else DEFAULT_OVERLOAD_HOLD_SECONDS
        remaining = list(second_queue)
        turned_off: list[ConfigEntry] = []
        elapsed = 0
        while True:
            await asyncio.sleep(OVERLOAD_METER_POLL_SECONDS)
            elapsed += OVERLOAD_METER_POLL_SECONDS
            if elapsed < OVERLOAD_WAIT_SECONDS:
                continue
            if self._zones.overload_cleared():
                return True, turned_off
            if self._zones.overload_awaits_meter():
                continue
            if not remaining:
                return False, turned_off
            if elapsed >= hold:
                LOGGER.warning(
                    "OVERLOAD: No reading showed the overload gone in %s s; "
                    "turning off the rest of the second queue",
                    hold,
                )
                turned_off += await self._turn_off(remaining)
                return False, turned_off
            load = step.reading_after(meter_state(self._hass))
            if load is None or limits is None:
                continue
            picked = self._to_cover(remaining, limits, load)
            if not picked:
                continue
            step = ShedStep(self._hass, picked, dt_util.utcnow())
            turned_off += await self._turn_off(picked)
            remaining = [entry for entry in remaining if entry not in picked]
            if not remaining:
                return False, turned_off

    def _to_cover(
        self, remaining: list[ConfigEntry], limits: LoadLimits, load: float
    ) -> list[ConfigEntry]:
        """
        Return the devices on that draw power and cover the excess the meter shows.

        The always-on ones too, last by their priority: the second queue is the
        emergency, not the red zone.
        """
        candidates = [
            (get_current_priority(self._hass, entry), entry)
            for entry in remaining
            if (relay := self._hass.states.get(entry.data[CONF_SWITCH_ENTITY_ID]))
            and relay.state == STATE_ON
            and draws_power(self._hass, entry)
        ]
        return to_cover(
            candidates, load - limits.limit_w + limits.margin_w, self._power
        )

    def _power(self, entry: ConfigEntry) -> float:
        """Return what the device draws now; its expected power without a reading."""
        watts = device_watts(self._hass, entry)
        return (
            watts if watts is not None else self._power_memory.expected_power(entry)[0]
        )

    async def _turn_off(self, entries: list[ConfigEntry]) -> list[ConfigEntry]:
        """
        Turn off the devices; return the ones whose command HA accepted.

        An emergency: every device gets the command, a deferred one too,
        without waiting for the answer or counting attempts.
        """
        accepted: list[ConfigEntry] = []
        for entry in entries:
            LOGGER.info(
                "OVERLOAD: Turning off device %s (%s)",
                get_device_name_from_entry(entry),
                get_device_id_from_entry(entry),
            )
            if await self._strategies.async_command(entry, Direction.TURN_OFF):
                accepted.append(entry)
        return accepted
