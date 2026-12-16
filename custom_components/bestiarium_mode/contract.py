"""
What the other Bestiarium integrations read of bestiarium_mode.

The zone sensors and the mode select are found by unique id (their entity_ids
can be renamed); the load limits are read from the entry's data.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

DOMAIN = "bestiarium_mode"

MODE_SELECT_UNIQUE_ID = "select"
ZONE_SENSOR_UNIQUE_ID = "power_load_{zone}"

# On the red zone sensor: its threshold in W
ATTR_RED_THRESHOLD = "red_threshold"
# On the overload sensor while the action's overload awaits the meter
ATTR_AWAITING_METER = "awaiting_meter"

CONF_AC_LOAD_LIMITS = "ac_load_limits"
CONF_AC_POWER_SENSOR = "ac_power_sensor"
CONF_AC_LOAD_LIMIT_W = "ac_load_limit_w"
CONF_AC_ZONE_HYSTERESIS_PERCENT = "ac_zone_hysteresis_percent"
CONF_AC_OVERLOAD_HOLD_SECONDS = "ac_overload_hold_seconds"

DEFAULT_ZONE_HYSTERESIS_PERCENT = 3
DEFAULT_OVERLOAD_HOLD_SECONDS = 30


@dataclass(frozen=True)
class LoadLimits:
    """The power sensor of the zones, the load limit, its margin and the hold."""

    power_sensor: str
    limit_w: float
    margin_w: float
    hold_seconds: float


def load_limits(entry: ConfigEntry) -> LoadLimits | None:
    """Return the load limits of a mode entry; None if they are not configured."""
    limits = entry.data.get(CONF_AC_LOAD_LIMITS) or {}
    power_sensor = limits.get(CONF_AC_POWER_SENSOR)
    limit_w = limits.get(CONF_AC_LOAD_LIMIT_W)
    if not (power_sensor and limit_w):
        return None
    return LoadLimits(
        power_sensor=power_sensor,
        limit_w=limit_w,
        margin_w=limit_w
        * limits.get(CONF_AC_ZONE_HYSTERESIS_PERCENT, DEFAULT_ZONE_HYSTERESIS_PERCENT)
        / 100,
        hold_seconds=limits.get(
            CONF_AC_OVERLOAD_HOLD_SECONDS, DEFAULT_OVERLOAD_HOLD_SECONDS
        ),
    )
