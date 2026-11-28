"""Custom types for bestiarium_climate."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry


type BestiariumClimateConfigEntry = ConfigEntry[dict[str, Any]]
