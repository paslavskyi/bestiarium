"""
Custom integration to integrate Bestiarium Climate with Home Assistant.

For more details about this integration, please refer to
https://github.com/paslavskyi/bestiarium
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.const import Platform

from .balancer import BalancingCoordinator, remove_stale_issues
from .const import DOMAIN, LOGGER
from .follow import async_follow_renames

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .data import BestiariumClimateConfigEntry

PLATFORMS: list[Platform] = [
    Platform.CLIMATE,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BestiariumClimateConfigEntry,
) -> bool:
    """Set up Bestiarium Climate from a config entry."""
    LOGGER.debug("Setting up Bestiarium Climate for entry %s", entry.entry_id)

    coordinator = BalancingCoordinator(hass, entry)
    await coordinator.async_load()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.start()

    configuration = _configuration(entry)

    async def _async_reload_on_change(
        hass: HomeAssistant, entry: BestiariumClimateConfigEntry
    ) -> None:
        """
        Reload when the configuration changes, not the options.

        The control settings (options) are read on every use; a reload would
        stop the tolerance timers for nothing.
        """
        if _configuration(entry) != configuration:
            await hass.config_entries.async_reload(entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(_async_reload_on_change))
    entry.async_on_unload(async_follow_renames(hass, entry))
    return True


def _configuration(entry: BestiariumClimateConfigEntry) -> tuple[Any, ...]:
    """Return the entry's data and subentries, compared for a reload."""
    return (
        dict(entry.data),
        {
            subentry_id: (subentry.title, dict(subentry.data))
            for subentry_id, subentry in entry.subentries.items()
        },
    )


async def async_remove_entry(
    hass: HomeAssistant, entry: BestiariumClimateConfigEntry
) -> None:
    """Delete the Repairs issues of the removed entry."""
    remove_stale_issues(hass, entry.entry_id, set())


async def async_unload_entry(
    hass: HomeAssistant,
    entry: BestiariumClimateConfigEntry,
) -> bool:
    """Unload a config entry."""
    LOGGER.debug("Unloading Bestiarium Climate entry %s", entry.entry_id)

    # The coordinator first: a cycle while the thermostats go would turn off
    # the others. Stopped, it decides nothing and sets no timer.
    hass.data[DOMAIN][entry.entry_id].stop()
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok
