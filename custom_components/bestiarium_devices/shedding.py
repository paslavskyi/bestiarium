"""
A step of shedding load: which devices it turns off, and when the next may go.

The red zone and the overload's second queue turn off the least important
devices that draw power. Their next step is decided only on a reading of the
meter made after the relays answered (DEV-025): a reading made before does not
yet see what was turned off (RISK-037).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.const import STATE_OFF, STATE_UNAVAILABLE, STATE_UNKNOWN

from .const import CONF_POWER_SENSOR_ENTITY_ID, CONF_SWITCH_ENTITY_ID, ControlSettings
from .helpers import state_watts

if TYPE_CHECKING:
    from datetime import datetime

    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant, State

    from .power_memory import PowerMemory


def device_watts(hass: HomeAssistant, entry: ConfigEntry) -> float | None:
    """Return what the device's own power sensor shows; None if it shows none."""
    return state_watts(hass.states.get(entry.data[CONF_POWER_SENSOR_ENTITY_ID]))


def draws_power(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """
    Return whether turning the device off frees power.

    Below its idle power it frees nothing. A device whose sensor shows nothing
    is taken to draw. A sensor that has not yet seen the device start shows it
    idle too: then another device goes, which frees power as well.
    """
    watts = device_watts(hass, entry)
    return watts is None or watts >= ControlSettings.of(entry).idle_power_w


def to_cover(
    hass: HomeAssistant,
    power_memory: PowerMemory,
    candidates: list[tuple[int, ConfigEntry]],
    excess: float,
) -> list[ConfigEntry]:
    """
    Return the least important candidates whose power covers the excess.

    A device's power is what its own sensor shows, its expected power without
    a reading. At least one: an excess the meter no longer shows still asks for
    a step. Of two with the same priority the one listed first goes first.
    """
    picked: list[ConfigEntry] = []
    covered = 0.0
    for _priority, entry in sorted(candidates, key=lambda candidate: candidate[0]):
        picked.append(entry)
        watts = device_watts(hass, entry)
        covered += watts if watts is not None else power_memory.expected_power(entry)[0]
        if covered >= excess:
            break
    return picked


class ShedStep:
    """The relays a step turns off, to tell a reading made after their answers."""

    def __init__(
        self, hass: HomeAssistant, entries: list[ConfigEntry], sent: datetime
    ) -> None:
        """Remember the relays not off yet; call before the commands are sent."""
        self._hass = hass
        self._sent = sent
        self._relays = [
            relay
            for entry in entries
            if _awaitable(hass.states.get(relay := entry.data[CONF_SWITCH_ENTITY_ID]))
        ]

    def answered(self) -> bool:
        """Return whether every relay is off or gone."""
        return not any(_awaitable(self._hass.states.get(r)) for r in self._relays)

    def reading_after(self, meter: State | None) -> float | None:
        """Return the meter's last reading if it came after every answer."""
        watts = state_watts(meter)
        if meter is None or watts is None or not self.answered():
            return None
        answers = [
            state.last_changed
            for relay in self._relays
            if (state := self._hass.states.get(relay)) and state.state == STATE_OFF
        ]
        return watts if meter.last_reported > max([self._sent, *answers]) else None


def _awaitable(state: State | None) -> bool:
    """Return whether a relay may still answer: it is there and not off."""
    return state is not None and state.state not in (
        STATE_OFF,
        STATE_UNAVAILABLE,
        STATE_UNKNOWN,
    )
