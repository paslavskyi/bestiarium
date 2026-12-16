"""Constants for bestiarium_mode."""

from logging import Logger, getLogger

from .contract import (
    CONF_AC_LOAD_LIMIT_W,
    CONF_AC_LOAD_LIMITS,
    CONF_AC_OVERLOAD_HOLD_SECONDS,
    CONF_AC_POWER_SENSOR,
    CONF_AC_ZONE_HYSTERESIS_PERCENT,
    DEFAULT_OVERLOAD_HOLD_SECONDS,
    DEFAULT_ZONE_HYSTERESIS_PERCENT,
    DOMAIN,
)

__all__ = [
    "CONF_AC_LOAD_LIMITS",
    "CONF_AC_LOAD_LIMIT_W",
    "CONF_AC_OVERLOAD_HOLD_SECONDS",
    "CONF_AC_POWER_SENSOR",
    "CONF_AC_ZONE_HYSTERESIS_PERCENT",
    "DEFAULT_OVERLOAD_HOLD_SECONDS",
    "DEFAULT_ZONE_HYSTERESIS_PERCENT",
    "DOMAIN",
]

LOGGER: Logger = getLogger(__package__)

CONF_AC_YELLOW_ZONE_PERCENT = "ac_yellow_zone_percent"
CONF_AC_RED_ZONE_PERCENT = "ac_red_zone_percent"
CONF_AC_OVERLOAD_RECOVERY_SECONDS = "ac_overload_recovery_seconds"  # green's pause
CONF_AC_POWER_TOLERANCE_SECONDS = "ac_power_tolerance_seconds"
# The soft overload (DEV-025): a load at the limit or more stays red, below
# this % of the limit and for at most this long
CONF_AC_SOFT_OVERLOAD_PERCENT = "ac_soft_overload_percent"
CONF_AC_SOFT_OVERLOAD_MAX_SECONDS = "ac_soft_overload_max_seconds"
# The switch "Soft overload": in the entry's data, outside the load limits, so
# the limits form does not overwrite it
CONF_SOFT_OVERLOAD = "soft_overload"
SOFT_OVERLOAD_UNIQUE_ID = "soft_overload"

# Default values
DEFAULT_YELLOW_ZONE_PERCENT = 75
DEFAULT_RED_ZONE_PERCENT = 90
DEFAULT_OVERLOAD_RECOVERY_SECONDS = 30
DEFAULT_POWER_TOLERANCE_SECONDS = 60
DEFAULT_SOFT_OVERLOAD_PERCENT = 110
DEFAULT_SOFT_OVERLOAD_MAX_SECONDS = 30

# AC load limit range (W), shared by the config flow and the limit entity
LOAD_LIMIT_MIN_W = 1
LOAD_LIMIT_MAX_W = 100000

EVENT_LOAD_LIMIT_CHANGED = f"{DOMAIN}_load_limit_changed"
SIGNAL_ZONE_CHANGED = f"{DOMAIN}_zone_changed_{{}}"
SERVICE_TRIGGER_OVERLOAD = "trigger_overload"
ATTR_SOURCE = "source"
# Sent by the reconfigure form: ({old name: new name}, [removed names])
SIGNAL_MODES_RENAMED = f"{DOMAIN}_options_renamed"
