"""
Repairs of Bestiarium Climate: settings of a thermostat a person must fix.

A setting a person must fix is a Repairs issue (docs/concepts/problem-reporting.md),
fixed in its own form: the socket of an air conditioner thermostat that is
gone, or another switch for a thermostat on a Bestiarium Devices relay. The
entry reloads with the fix.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlow
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import selector

from .config_flow import socket_schema, switch_error
from .const import (
    CONF_POWER_SOCKET,
    CONF_TARGET_SWITCH,
    DOMAIN,
    DOMAIN_SWITCH,
    ISSUE_SOCKET_GONE,
    ISSUE_SWITCH_IS_DEVICE,
)
from .devices import device_of_relay

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.data_entry_flow import FlowResult


def set_issue(  # noqa: PLR0913
    hass: HomeAssistant,
    issue_id: str,
    key: str,
    active: bool,  # noqa: FBT001
    *,
    placeholders: dict[str, str],
    data: dict[str, str],
) -> None:
    """Create a fixable warning while active; delete it once not."""
    if not active:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=key,
        translation_placeholders=placeholders,
        data=data,
    )


async def async_create_fix_flow(
    hass: HomeAssistant,  # noqa: ARG001
    issue_id: str,
    data: dict[str, str] | None,
) -> RepairsFlow:
    """Return the fix of the issue: the socket's, the device relay's, or none."""
    if issue_id.startswith(ISSUE_SOCKET_GONE):
        return SocketRepairFlow(data or {})
    if issue_id.startswith(ISSUE_SWITCH_IS_DEVICE):
        return ThermostatSwitchRepairFlow(data or {})
    return StaleRepairFlow()


class _GoneRepairFlow(RepairsFlow):
    """A fix whose thermostat may be gone: then its issue goes too."""

    def _gone(self, reason: str) -> FlowResult:
        ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
        return self.async_abort(reason=reason)


class StaleRepairFlow(_GoneRepairFlow):
    """An issue of a kind that no longer exists: nothing to fix, it goes."""

    async def async_step_init(
        self,
        user_input: dict[str, Any] | None = None,  # noqa: ARG002
    ) -> FlowResult:
        """Delete the issue."""
        return self._gone("issue_removed")


class SocketRepairFlow(_GoneRepairFlow):
    """Show the socket of a thermostat, gone from HA; save another or none."""

    def __init__(self, data: dict[str, str]) -> None:
        """Remember which thermostat to fix."""
        self._entry_id = data["entry_id"]
        self._subentry_id = data["subentry_id"]

    async def async_step_init(
        self,
        _user_input: dict[str, Any] | None = None,  # the issue's id from HA
    ) -> FlowResult:
        """Open the form: nothing is saved before it is sent."""
        return await self.async_step_socket()

    async def async_step_socket(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Show the socket field; save what is chosen, a cleared field too."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or self._subentry_id not in entry.subentries:
            return self._gone("thermostat_removed")
        subentry = entry.subentries[self._subentry_id]
        if user_input is not None:
            data = {k: v for k, v in subentry.data.items() if k != CONF_POWER_SOCKET}
            if socket := user_input.get(CONF_POWER_SOCKET):
                data[CONF_POWER_SOCKET] = socket
            self.hass.config_entries.async_update_subentry(entry, subentry, data=data)
            ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
            return self.async_create_entry(data={})
        return self.async_show_form(
            step_id="socket",
            data_schema=vol.Schema(socket_schema(subentry.data)),
            description_placeholders={
                "thermostat": subentry.title,
                "socket": subentry.data.get(CONF_POWER_SOCKET, ""),
            },
        )


class ThermostatSwitchRepairFlow(_GoneRepairFlow):
    """Give a thermostat on a Bestiarium Devices relay a switch of its own."""

    def __init__(self, data: dict[str, str]) -> None:
        """Remember the thermostat."""
        self._entry_id = data["entry_id"]
        self._subentry_id = data["subentry_id"]

    async def async_step_init(
        self,
        _user_input: dict[str, Any] | None = None,  # the issue's id from HA
    ) -> FlowResult:
        """Open the form: nothing is saved before it is sent."""
        return await self.async_step_target_switch()

    async def async_step_target_switch(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Ask another switch; save it once valid."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or self._subentry_id not in entry.subentries:
            return self._gone("thermostat_removed")
        thermostat = entry.subentries[self._subentry_id]
        device = device_of_relay(self.hass, thermostat.data[CONF_TARGET_SWITCH])
        errors: dict[str, str] = {}
        if user_input is not None:
            switch = user_input[CONF_TARGET_SWITCH]
            if error := switch_error(self.hass, switch, besides=thermostat.subentry_id):
                errors[CONF_TARGET_SWITCH] = error
            else:
                self.hass.config_entries.async_update_subentry(
                    entry,
                    thermostat,
                    data={**thermostat.data, CONF_TARGET_SWITCH: switch},
                )
                return self.async_create_entry(data={})
        return self.async_show_form(
            step_id="target_switch",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_TARGET_SWITCH): selector.EntitySelector(
                        selector.EntitySelectorConfig(domain=DOMAIN_SWITCH)
                    )
                }
            ),
            errors=errors,
            description_placeholders={
                "thermostat": thermostat.title,
                "device": device.title if device else "",
            },
        )
