"""Switch platform for bestiarium_mode: the soft overload (DEV-025)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory

from .const import CONF_SOFT_OVERLOAD, SOFT_OVERLOAD_UNIQUE_ID

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .data import BestiariumModeConfigEntry
    from .zones import ZoneTracker


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: BestiariumModeConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the switch, if the AC load limits are configured."""
    if (tracker := entry.runtime_data) is not None:
        async_add_entities([SoftOverloadSwitch(tracker, entry)])


class SoftOverloadSwitch(SwitchEntity):
    """
    On: a load at the limit or more is a soft overload for a while.

    A setting the home's automations change (the grid is there or not), so an
    entity. Its value lives in the entry's data: it survives a restart, and
    changing it reloads nothing.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "soft_overload"
    _attr_unique_id = SOFT_OVERLOAD_UNIQUE_ID
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, tracker: ZoneTracker, entry: BestiariumModeConfigEntry) -> None:
        """Change the zones of the tracker."""
        self._tracker = tracker
        self._entry = entry

    @property
    def is_on(self) -> bool:
        """Return whether the soft overload is allowed."""
        return self._entry.data.get(CONF_SOFT_OVERLOAD, False)

    async def async_turn_on(self, **kwargs: Any) -> None:  # noqa: ARG002
        """Allow the soft overload."""
        self._set(on=True)

    async def async_turn_off(self, **kwargs: Any) -> None:  # noqa: ARG002
        """Forbid the soft overload: a load at the limit is an overload at once."""
        self._set(on=False)

    def _set(self, *, on: bool) -> None:
        if on == self.is_on:
            return
        self.hass.config_entries.async_update_entry(
            self._entry, data={**self._entry.data, CONF_SOFT_OVERLOAD: on}
        )
        self.async_write_ha_state()
        self._tracker.async_soft_overload_changed()
