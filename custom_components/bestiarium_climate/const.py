"""Constants for bestiarium_climate."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from datetime import timedelta
from enum import StrEnum
from logging import Logger, getLogger
from typing import TYPE_CHECKING, Any, Self, TypedDict

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

LOGGER: Logger = getLogger(__package__)

DOMAIN = "bestiarium_climate"
DOMAIN_BESTIARIUM_MODE = "bestiarium_mode"
DOMAIN_BESTIARIUM_DEVICES = "bestiarium_devices"

# Subentry types
# Any switch, read by its power sensor if it has one; auto, off and manual
SUBENTRY_TYPE_UNIVERSAL = "universal_thermostat"
# Any climate of an air conditioner, read by its power sensor (DEV-013)
SUBENTRY_TYPE_AC = "ac_thermostat"
THERMOSTAT_TYPES = (SUBENTRY_TYPE_UNIVERSAL, SUBENTRY_TYPE_AC)

# Config keys — entry-level
CONF_CAPACITY = "capacity"
CONF_MIN_WORKING_TIME = "min_working_time"
CONF_RECOVERY_TIMEOUT = "recovery_timeout"

# Config keys — the power sensor of a thermostat's switch
CONF_POWER_ENTITY = "power_entity"
CONF_MIN_POWER = "min_power"
CONF_POWER_HYSTERESIS = "power_hysteresis_percent"
CONF_POWER_DELAY = "power_delay_seconds"
CONF_POWER_TOLERANCE = "power_tolerance_seconds"
# The socket that powers the device: cut when it does not turn off (DEV-010)
CONF_POWER_SOCKET = "power_socket"
DEFAULT_POWER_HYSTERESIS_PERCENT = 20
DEFAULT_POWER_DELAY_SECONDS = 10
DEFAULT_POWER_TOLERANCE_SECONDS = 60
# A universal thermostat's switch runs at or above it (an idling AC ~40 W)
DEFAULT_UNIVERSAL_MIN_POWER = 20.0

# Config keys — thermostat subentry
CONF_THERMOSTAT_NAME = "name"
CONF_TEMPERATURE_SENSOR = "temperature_sensor"
CONF_TARGET_SWITCH = "target_switch"
CONF_THERMOSTAT_MODE = "thermostat_mode"
CONF_MIN_TEMP = "min_temp"
CONF_MAX_TEMP = "max_temp"
CONF_COLD_TOLERANCE = "cold_tolerance"
CONF_HOT_TOLERANCE = "hot_tolerance"
CONF_MIN_CYCLE_DURATION = "min_cycle_duration"
CONF_HEATER_POWER = "heater_power"

# Config keys — air conditioner thermostat subentry
CONF_AIR_CONDITIONER = "air_conditioner"
# Auto heats to the target plus it, cools to the target minus it
CONF_SETPOINT_MARGIN = "setpoint_margin"
DEFAULT_SETPOINT_MARGIN = 1.0

# Defaults
DEFAULT_CAPACITY = 1
DEFAULT_MIN_WORKING_TIME = timedelta(minutes=20)
DEFAULT_RECOVERY_TIMEOUT = timedelta(hours=1)
DEFAULT_TOLERANCE = 0.3
CAPACITY_MIN = 0
CAPACITY_MAX = 100
CAPACITY_STEP = 1

# Balancing
BALANCING_INTERVAL_SECONDS = 60
# How long an air conditioner has to show its power after an "on", by the mode
# it was sent in (FR-040); never less than a balancing cycle
CONF_START_TIME_HEAT = "start_time_heat_seconds"
CONF_START_TIME_COOL = "start_time_cool_seconds"
DEFAULT_START_TIME_HEAT_SECONDS = 120
DEFAULT_START_TIME_COOL_SECONDS = 60
MAX_START_TIME_SECONDS = 600
MIN_START_TIME_SECONDS = BALANCING_INTERVAL_SECONDS
EVENT_DEVICE_ROTATED_IN = "bestiarium_climate_device_rotated_in"
EVENT_DEVICE_ROTATED_OUT = "bestiarium_climate_device_rotated_out"
# The stepwise "off" ran out of attempts; then it cut the socket (DEV-010)
EVENT_SWITCH_OUT_OF_CONTROL = "bestiarium_climate_switch_out_of_control"
EVENT_POWER_CUT = "bestiarium_climate_power_cut"
# Red or overload turned a manual thermostat off (FR-029)
EVENT_MANUAL_TURNED_OFF = "bestiarium_climate_manual_turned_off"
SIGNAL_CONTROL_CHANGED = f"{DOMAIN}_control_changed_{{}}"
# A switch read by power changed: the balancer decides again
SIGNAL_SWITCH_CHANGED = f"{DOMAIN}_switch_changed_{{}}"
# The auto mode of an air conditioner thermostat changed
SIGNAL_AUTO_MODE_CHANGED = f"{DOMAIN}_auto_mode_changed_{{}}"

# The thermostats' state the balancer keeps across restarts (Store)
STORAGE_KEY = f"{DOMAIN}.thermostats"
STORAGE_VERSION = 1
# 1.2: the series of each direction and "Not responding", not one count of tries
STORAGE_MINOR_VERSION = 2
SAVE_DELAY_SECONDS = 10


def _setting(default: int, low: int, high: int) -> Any:
    """Return a control setting with the bounds of its field in the options form."""
    return field(default=default, metadata={"min": low, "max": high})


@dataclass(frozen=True)
class ControlSettings:
    """
    How the balancer controls the thermostats' switches: options of the entry.

    See docs/concepts/stability.md. A switch that does not turn on for
    `attempts` balancing cycles is deferred for the recovery timeout of the
    entry. One that does not turn off gets `off_attempts` "off"s
    `off_interval_seconds` apart, then the event, then its socket is cut
    (stepwise.py).
    """

    attempts: int = _setting(7, 1, 20)
    tolerance_seconds: int = _setting(60, 0, 600)
    hysteresis_seconds: int = _setting(60, 0, 600)
    off_attempts: int = _setting(3, 1, 10)
    off_interval_seconds: int = _setting(300, 30, 3600)

    @classmethod
    def of(cls, entry: ConfigEntry) -> Self:
        """Return the settings of the entry; a missing option is its default."""
        return cls(
            **{
                f.name: entry.options[f.name]
                for f in fields(cls)
                if f.name in entry.options
            }
        )


# The load zones are read from the four zone sensors of Bestiarium Mode, found
# by unique_id: the whole contract between the two integrations
ZONE_SENSOR_UNIQUE_ID = "power_load_{zone}"
# In the red zone one heater goes off every 5 s, as the red strategy of devices
RED_STEP_SECONDS = 5
# In green one heater starts at a time; the next once the load has shown it
START_STEP_SECONDS = 10
# The changes of Bestiarium Devices within this make one search of what powers
# the switches (devices.PowerSupply) and one decision
POWER_CHANGE_COOLDOWN_SECONDS = 1
# A start fits when load + heater power <= the red threshold (devices, DEV-006).
# The load is the power sensor of bestiarium_mode, the threshold its red zone
# sensor's attribute, the power the expected power of the bestiarium_devices
# device whose relay is the switch, else the thermostat's own, else large.
MODE_AC_LOAD_LIMITS = "ac_load_limits"
MODE_AC_POWER_SENSOR = "ac_power_sensor"
MODE_RED_THRESHOLD = "red_threshold"
DEVICES_SWITCH = "switch_entity_id"
DEVICES_POWER_SENSOR = "power_sensor_entity_id"
DEVICES_EXPECTED_POWER_UNIQUE_ID = "{entry_id}_expected_power"
DEVICES_ESTIMATE_SOURCE = "estimate_source"
DEVICES_LARGE_DEFAULT = "large_device_default"
LARGE_HEATER_POWER_W = 2000
ISSUE_SWITCH_IS_DEVICE = "switch_is_device"
ISSUE_SOCKET_GONE = "socket_gone"


class SwitchOutOfControlData(TypedDict):
    """The payload of EVENT_SWITCH_OUT_OF_CONTROL."""

    thermostat: str | None
    switch_entity_id: str
    # What the thermostat's power sensor reads; None without one
    power: float | None
    attempts: int


class DeviceRotatedData(TypedDict):
    """The payload of EVENT_DEVICE_ROTATED_IN and EVENT_DEVICE_ROTATED_OUT."""

    thermostat: str
    switch_entity_id: str
    working_time_coefficient: float
    temperature_diff: float


class PowerCutData(TypedDict):
    """The payload of EVENT_POWER_CUT."""

    thermostat: str | None
    switch_entity_id: str
    socket_entity_id: str


class ManualCause(StrEnum):
    """Why the zone turned a manual thermostat off."""

    # The home entered red or overload
    ZONE_ENTERED = "zone_entered"
    # A person turned it on while the zone was red or overload
    TURNED_ON = "turned_on"


class ManualTurnedOffData(TypedDict):
    """The payload of EVENT_MANUAL_TURNED_OFF."""

    thermostat: str
    switch_entity_id: str
    # red or overload
    zone: str
    cause: str


class Zone(StrEnum):
    """The load zone the climate follows; NONE: no load limits configured."""

    GREEN = "green"
    YELLOW = "yellow"
    RED = "red"
    OVERLOAD = "overload"
    PAUSE = "pause"
    NO_DATA = "no_data"
    NONE = "none"


SENSOR_ZONES = (Zone.OVERLOAD, Zone.RED, Zone.YELLOW, Zone.GREEN)


# The zones whose entry turns off at once what runs unwanted (FR-029), and in
# which the steps of the stepwise "off" go a cycle apart at most
SHEDDING_ZONES = (Zone.RED, Zone.OVERLOAD)


class ControlState(StrEnum):
    """The control state of a thermostat, the most important problem first."""

    SWITCH_UNAVAILABLE = "switch_unavailable"
    # It runs while its thermostat wants it off: the stepwise "off" (DEV-010)
    NOT_TURNING_OFF = "not_turning_off"
    UNRESPONSIVE = "unresponsive"
    NO_TEMPERATURE = "no_temperature"
    # The device that powers the heater is off: no fault (decision 28)
    NO_POWER = "no_power"
    NORMAL = "normal"


# Presets (same keys as generic_thermostat)
PRESET_KEYS = ("away", "comfort", "eco", "home", "sleep", "activity")
CONF_PRESETS = {p: f"{p}_temp" for p in PRESET_KEYS}

# Entity domains and device classes
DOMAIN_SWITCH = "switch"
DOMAIN_SENSOR = "sensor"
DOMAIN_CLIMATE = "climate"
DEVICE_CLASS_POWER = "power"
DEVICE_CLASS_TEMPERATURE = "temperature"


class ClimateMode(StrEnum):
    """Heating or cooling mode of a thermostat."""

    HEATING = "heating"
    COOLING = "cooling"
