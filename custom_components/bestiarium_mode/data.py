"""Custom types for bestiarium_mode."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .contract import load_limits

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .zones import ZoneTracker


# The zone tracker, if the AC load limits are configured
type BestiariumModeConfigEntry = ConfigEntry[ZoneTracker | None]


def power_load_monitoring_configured(entry: BestiariumModeConfigEntry) -> bool:
    """Return True if a power sensor and a load limit are configured."""
    return load_limits(entry) is not None
