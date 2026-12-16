"""
The power load zone of the home: one zone at a time.

Up at once; down only below the threshold minus a margin; green only after a
pause; no data only after a tolerance (docs/concepts/stability.md). An action
may raise the overload ahead of the meter, which cannot lower it during a hold,
until it shows the overload itself. With the switch "Soft overload" on, a load
at the limit or more stays red for a while, below the soft limit (DEV-025).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, Platform
from homeassistant.core import Event, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AC_LOAD_LIMITS,
    CONF_AC_OVERLOAD_RECOVERY_SECONDS,
    CONF_AC_POWER_TOLERANCE_SECONDS,
    CONF_AC_RED_ZONE_PERCENT,
    CONF_AC_SOFT_OVERLOAD_MAX_SECONDS,
    CONF_AC_SOFT_OVERLOAD_PERCENT,
    CONF_AC_YELLOW_ZONE_PERCENT,
    CONF_SOFT_OVERLOAD,
    DEFAULT_OVERLOAD_RECOVERY_SECONDS,
    DEFAULT_POWER_TOLERANCE_SECONDS,
    DEFAULT_RED_ZONE_PERCENT,
    DEFAULT_SOFT_OVERLOAD_MAX_SECONDS,
    DEFAULT_SOFT_OVERLOAD_PERCENT,
    DEFAULT_YELLOW_ZONE_PERCENT,
    DOMAIN,
    EVENT_LOAD_LIMIT_CHANGED,
    LOGGER,
    SIGNAL_ZONE_CHANGED,
    SOFT_OVERLOAD_UNIQUE_ID,
)
from .contract import load_limits

if TYPE_CHECKING:
    from datetime import datetime

    from homeassistant.core import CALLBACK_TYPE, HomeAssistant, State

    from .data import BestiariumModeConfigEntry


class Zone(StrEnum):
    """The power load zone; the zone sensors show the four with a threshold."""

    NO_DATA = "no_data"
    PAUSE = "pause"  # green on pause: below yellow, not green yet
    GREEN = "green"
    YELLOW = "yellow"
    RED = "red"
    OVERLOAD = "overload"


# How high a zone is: up is at once, down needs the margin
_LEVEL = {
    Zone.NO_DATA: -1,
    Zone.PAUSE: 0,
    Zone.GREEN: 0,
    Zone.YELLOW: 1,
    Zone.RED: 2,
    Zone.OVERLOAD: 3,
}


@dataclass(frozen=True)
class ZoneConfig:
    """The thresholds of the zones and the parameters of their changes."""

    power_sensor_id: str
    yellow_threshold: float
    red_threshold: float
    limit_w: float
    margin_w: float
    pause_seconds: float
    tolerance_seconds: float
    hold_seconds: float
    soft_limit_w: float
    soft_max_seconds: float

    @classmethod
    def of(cls, entry: BestiariumModeConfigEntry) -> ZoneConfig:
        """Read the AC load limits of the entry, with the defaults."""
        shared = load_limits(entry)
        if shared is None:
            msg = "no AC load limits"
            raise ValueError(msg)
        limits: dict[str, Any] = entry.data[CONF_AC_LOAD_LIMITS]
        limit_w = shared.limit_w
        return cls(
            power_sensor_id=shared.power_sensor,
            yellow_threshold=limit_w
            * limits.get(CONF_AC_YELLOW_ZONE_PERCENT, DEFAULT_YELLOW_ZONE_PERCENT)
            / 100,
            red_threshold=limit_w
            * limits.get(CONF_AC_RED_ZONE_PERCENT, DEFAULT_RED_ZONE_PERCENT)
            / 100,
            limit_w=limit_w,
            margin_w=shared.margin_w,
            pause_seconds=limits.get(
                CONF_AC_OVERLOAD_RECOVERY_SECONDS, DEFAULT_OVERLOAD_RECOVERY_SECONDS
            ),
            tolerance_seconds=limits.get(
                CONF_AC_POWER_TOLERANCE_SECONDS, DEFAULT_POWER_TOLERANCE_SECONDS
            ),
            hold_seconds=shared.hold_seconds,
            soft_limit_w=limit_w
            * limits.get(CONF_AC_SOFT_OVERLOAD_PERCENT, DEFAULT_SOFT_OVERLOAD_PERCENT)
            / 100,
            soft_max_seconds=limits.get(
                CONF_AC_SOFT_OVERLOAD_MAX_SECONDS, DEFAULT_SOFT_OVERLOAD_MAX_SECONDS
            ),
        )

    def zone_of(self, power: float) -> Zone:
        """Return the zone of a load by the thresholds alone."""
        if power >= self.limit_w:
            return Zone.OVERLOAD
        if power >= self.red_threshold:
            return Zone.RED
        if power >= self.yellow_threshold:
            return Zone.YELLOW
        return Zone.GREEN


def _watts(state: State | None) -> float | None:
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    try:
        return float(state.state)
    except ValueError:
        return None


class ZoneTracker:
    """The current zone of a mode entry, told by a dispatcher signal."""

    def __init__(self, hass: HomeAssistant, entry: BestiariumModeConfigEntry) -> None:
        """Follow the power sensor of the entry; call async_start."""
        self._hass = hass
        self._entry = entry
        self.config = ZoneConfig.of(entry)
        self.zone = Zone.NO_DATA
        self._data_lost = False  # no data longer than the tolerance
        # The overload was raised by the action and the meter has not shown it
        self.awaiting_meter = False
        self._cancel_hold: CALLBACK_TYPE | None = None  # the overload is held
        self._hold_extended_until: datetime | None = None
        # Until then a signal repeats the last one: the meter's answer is not due
        self._repeat_until = dt_util.utc_from_timestamp(0)
        self._cancel_pause: CALLBACK_TYPE | None = None
        self._cancel_tolerance: CALLBACK_TYPE | None = None
        # The soft overload's episode: its time runs, or it has run out
        self._cancel_soft: CALLBACK_TYPE | None = None
        self._soft_expired = False
        self._unsubscribe: list[CALLBACK_TYPE] = []

    @callback
    def async_start(self) -> None:
        """Read the load now and follow its changes and the load limit."""
        self._unsubscribe = [
            async_track_state_change_event(
                self._hass, [self.config.power_sensor_id], self._on_power
            ),
            self._hass.bus.async_listen(EVENT_LOAD_LIMIT_CHANGED, self._on_limit),
        ]
        self._update()

    @callback
    def async_stop(self) -> None:
        """Stop following the load."""
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe = []
        self._cancel_timers()

    @callback
    def async_trigger_overload(self, source: str) -> None:
        """
        Raise the overload now and hold it against the meter.

        A meter that shows the overload needs no hold: it leads the zone. A
        repeat puts nothing off: during the hold it only extends it, and within
        the first call's hold time the meter's answer is not due again (the
        balancer's second queue).
        """
        now = dt_util.utcnow()
        hold = timedelta(seconds=self.config.hold_seconds)
        if self._cancel_hold:
            LOGGER.debug("Overload hold extended by %s", source)
            self._hold_extended_until = now + hold
            return
        repeat = now < self._repeat_until
        if repeat and self.zone is Zone.OVERLOAD:
            LOGGER.debug("Overload signal repeated by %s", source)
        else:
            LOGGER.warning("Overload triggered by %s", source)
        if not repeat:
            self._repeat_until = now + hold
        power = _watts(self._hass.states.get(self.config.power_sensor_id))
        if power is not None and power >= self.config.limit_w:
            self._set(Zone.OVERLOAD)  # a soft overload, if any, becomes hard
            return
        self._cancel_hold = async_call_later(
            self._hass, hold.total_seconds(), self._on_hold_timer
        )
        self.awaiting_meter = not repeat
        if self.zone is Zone.OVERLOAD:
            self._changed()  # the attribute of the overload sensor
        else:
            self._set(Zone.OVERLOAD)

    @callback
    def async_soft_overload_changed(self) -> None:
        """Apply the switch "Soft overload"; the hold and the episode go on."""
        self._update()

    @callback
    def _on_power(self, _event: Event) -> None:
        self._update()

    @callback
    def _on_limit(self, _event: Event) -> None:
        self.config = ZoneConfig.of(self._entry)
        self._update()
        self._changed()  # the thresholds the zone sensors show

    def _update(self) -> None:
        power = _watts(self._hass.states.get(self.config.power_sensor_id))
        if power is None:
            self._stop_pause()
            if self._data_lost and not self._cancel_hold:
                self._set(Zone.NO_DATA)
            if self._cancel_tolerance is None and not self._data_lost:
                self._cancel_tolerance = async_call_later(
                    self._hass, self.config.tolerance_seconds, self._on_tolerance
                )
            return
        if self._cancel_tolerance:
            self._cancel_tolerance()
            self._cancel_tolerance = None
        if self._data_lost:
            self._data_lost = False
            LOGGER.info("Power load data is back")
        config = self.config
        if self._cancel_hold:
            if power < config.limit_w:
                return
            self._cancel_hold()
            self._cancel_hold = None
            self._hold_extended_until = None
            self.awaiting_meter = False
            self._changed()
        up = self._soft_zone(power)
        down = config.zone_of(power + config.margin_w)
        if _LEVEL[up] > _LEVEL[self.zone]:
            self._set(Zone.PAUSE if up is Zone.GREEN else up)
        elif _LEVEL[down] < _LEVEL[self.zone]:
            self._set(Zone.PAUSE if down is Zone.GREEN else down)
        if self.zone is Zone.PAUSE:
            # Green after a pause below the yellow threshold minus the margin
            if down is Zone.GREEN:
                self._start_pause()
            else:
                self._stop_pause()

    def _soft_zone(self, power: float) -> Zone:
        """Return the zone a load goes up to: a soft overload is red."""
        config = self.config
        if self._episode_open() and power < config.limit_w - config.margin_w:
            LOGGER.info("Soft overload ended: the load is %s W", power)
            self._end_episode()
        up = config.zone_of(power)
        return Zone.RED if up is Zone.OVERLOAD and self._soft(power) else up

    def _soft(self, power: float) -> bool:
        """
        Return whether a load at the limit or more stays red: a soft overload.

        Only below the overload, with the switch on; not at the soft limit,
        nor once the episode's time has run out.
        """
        if self.zone is Zone.OVERLOAD or not self._soft_allowed():
            return False
        config = self.config
        if power >= config.soft_limit_w:
            LOGGER.warning(
                "Soft overload: %s W reached its limit %s W; now an overload",
                power,
                config.soft_limit_w,
            )
            return False
        if self._soft_expired:
            LOGGER.warning(
                "Soft overload lasted %s s; now an overload", config.soft_max_seconds
            )
            return False
        if self._cancel_soft is None:
            LOGGER.warning(
                "Soft overload: %s W at the limit %s W; red for at most %s s",
                power,
                config.limit_w,
                config.soft_max_seconds,
            )
            self._cancel_soft = async_call_later(
                self._hass, config.soft_max_seconds, self._on_soft_over
            )
        return True

    def _soft_allowed(self) -> bool:
        """Return whether the switch "Soft overload" is there, enabled and on."""
        registry = er.async_get(self._hass)
        entity_id = registry.async_get_entity_id(
            Platform.SWITCH, DOMAIN, SOFT_OVERLOAD_UNIQUE_ID
        )
        entity = registry.async_get(entity_id) if entity_id else None
        return (
            entity is not None
            and not entity.disabled
            and self._entry.data.get(CONF_SOFT_OVERLOAD, False)
        )

    def _episode_open(self) -> bool:
        return self._cancel_soft is not None or self._soft_expired

    def _end_episode(self) -> None:
        if self._cancel_soft:
            self._cancel_soft()
            self._cancel_soft = None
        self._soft_expired = False

    @callback
    def _on_soft_over(self, _now: object) -> None:
        """End the episode's time: a load at the limit or more is an overload."""
        self._cancel_soft = None
        self._soft_expired = True
        self._update()

    def _set(self, zone: Zone) -> None:
        if zone is not self.zone:
            if self.zone is Zone.PAUSE:
                self._stop_pause()
            if zone is Zone.OVERLOAD:
                self._end_episode()
            self.zone = zone
            self._changed()

    def _changed(self) -> None:
        async_dispatcher_send(
            self._hass, SIGNAL_ZONE_CHANGED.format(self._entry.entry_id)
        )

    def _start_pause(self) -> None:
        if self._cancel_pause is None:
            self._cancel_pause = async_call_later(
                self._hass, self.config.pause_seconds, self._on_pause_over
            )

    def _stop_pause(self) -> None:
        if self._cancel_pause:
            self._cancel_pause()
            self._cancel_pause = None

    @callback
    def _on_pause_over(self, _now: object) -> None:
        self._cancel_pause = None
        self._set(Zone.GREEN)

    @callback
    def _on_hold_timer(self, _now: object) -> None:
        """End the hold; if it was extended, stop awaiting the meter and go on."""
        self._cancel_hold = None
        self.awaiting_meter = False
        if self._hold_extended_until is None:
            self._update()
        else:
            self._cancel_hold = async_call_later(
                self._hass,
                max(0, (self._hold_extended_until - dt_util.utcnow()).total_seconds()),
                self._on_hold_timer,
            )
            self._hold_extended_until = None
        self._changed()

    @callback
    def _on_tolerance(self, _now: object) -> None:
        self._cancel_tolerance = None
        self._data_lost = True
        LOGGER.warning(
            "No power load data from %s for %s s",
            self.config.power_sensor_id,
            self.config.tolerance_seconds,
        )
        if not self._cancel_hold:
            self._set(Zone.NO_DATA)

    def _cancel_timers(self) -> None:
        self._stop_pause()
        self._end_episode()
        if self._cancel_hold:
            self._cancel_hold()
            self._cancel_hold = None
        if self._cancel_tolerance:
            self._cancel_tolerance()
            self._cancel_tolerance = None
