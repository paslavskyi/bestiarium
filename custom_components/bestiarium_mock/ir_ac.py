"""
The stand's IR air conditioner: a Hisense that hears its emitter.

It recognises a frame with the Kelon168 module of Bestiarium IR (the one its
air conditioners send with) and behaves as the real unit: a frame sets the
whole state; while the display is off, a frame other than "off" only lights
it; the display button switches it. Its power is its mock socket's: it draws
by its state, and a socket cut turns it off and leaves it deaf. Knobs: "IR
lost" (it hears nothing), "Ignores off", "Sensor offset" (its own sensor
reads warmer than the room), "Remote: off" (turned off without a frame),
"Warm-up" (how long after turning on it draws only the little of waking up).

One with a room warms or cools it while it heats or cools, and idles once
its own sensor reaches the setpoint (DEV-013).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.core import callback
from homeassistant.helpers.event import async_call_later

from ..bestiarium_ir.kelon168 import (  # noqa: TID252
    Kelon168Action,
    Kelon168Command,
    Kelon168Fan,
    Kelon168Mode,
)
from .const import IR_AC_POWER_W, IR_AC_ROOM_STEP_C, LOGGER, IrFrameOutcome

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from homeassistant.core import CALLBACK_TYPE, HomeAssistant

    from .const import MockIrAcSpec
    from .faults import MockSocket

STATES: dict[Kelon168Mode, str] = {
    Kelon168Mode.HEAT: "heat",
    Kelon168Mode.COOL: "cool",
    Kelon168Mode.AUTO: "auto",
    Kelon168Mode.DRY: "dry",
    Kelon168Mode.FAN: "fan_only",
}


class MockIrAc:
    """The unit: its state, its display, its knobs and the last frame it heard."""

    def __init__(
        self, hass: HomeAssistant, spec: MockIrAcSpec, socket: MockSocket
    ) -> None:
        """Start off, the display on."""
        self._hass = hass
        self.spec = spec
        self._socket = socket
        self.power = False
        self.mode = Kelon168Mode.HEAT
        self.temperature = 24
        self.fan = Kelon168Fan.AUTO
        self.display_on = True
        self.ir_lost = False
        self.ignores_off = False
        self.sensor_offset = 0.0
        # How long it draws only the little of waking up after turning on
        self.warmup_seconds = 0.0
        self._unsub_warmup: CALLBACK_TYPE | None = None
        # Its own sensor at the setpoint while it heats or cools
        self.idle = False
        self.last_frame: Kelon168Command | None = None
        self.last_outcome: IrFrameOutcome | None = None
        self._listeners: list[Callable[[], None]] = []
        self._unsub_socket: CALLBACK_TYPE | None = None

    @property
    def state(self) -> str:
        """Return the unit's state: off or its mode."""
        return STATES[self.mode] if self.power else "off"

    @callback
    def add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call the listener on every change; return its removal."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def start(self) -> None:
        """
        Follow the socket once both are restored; a socket restored off turns it off.

        Before, a socket not restored yet reads off and would turn it off.
        """
        self._unsub_socket = self._socket.add_listener(self._socket_changed)
        self._socket_changed()

    @callback
    def stop(self) -> None:
        """Stop following the socket."""
        if self._unsub_socket:
            self._unsub_socket()
        self._end_warmup()

    @callback
    def restore(
        self,
        *,
        power: bool,
        mode: Kelon168Mode,
        temperature: int,
        fan: Kelon168Fan,
        display_on: bool,
    ) -> None:
        """Restore the state the unit had before a restart."""
        self.power, self.mode, self.temperature = power, mode, temperature
        self.fan, self.display_on = fan, display_on
        self._draw()

    @callback
    def set_knob(self, knob: str, *, on: bool) -> None:
        """Set the knob "ir_lost" or "ignores_off"."""
        setattr(self, knob, on)
        self._changed()

    @callback
    def set_sensor_offset(self, offset: float) -> None:
        """Set how much warmer than the room its own sensor reads."""
        self.sensor_offset = offset
        self._changed()

    @callback
    def set_warmup(self, seconds: float) -> None:
        """Set how long a unit turned on draws only the little of waking up."""
        self.warmup_seconds = seconds
        self._changed()

    @callback
    def remote_off(self) -> None:
        """Turn the unit off as its remote does: no frame of the emitter."""
        self.power = False
        self._end_warmup()
        self._draw()

    @callback
    def follow_room(self, temperature: float) -> float:
        """
        Return the room's temperature after a step of the unit.

        Heating or cooling, it moves the room a step until its own sensor
        (the room plus the offset) reaches the setpoint; then it idles.
        """
        heating, cooling = self.state == "heat", self.state == "cool"
        sensed = temperature + self.sensor_offset
        idle = (heating and sensed >= self.temperature) or (
            cooling and sensed <= self.temperature
        )
        if idle != self.idle:
            self.idle = idle
            self._draw()
        if idle or not (heating or cooling):
            return temperature
        step = IR_AC_ROOM_STEP_C if heating else -IR_AC_ROOM_STEP_C
        return round(temperature + step, 1)

    @callback
    def hear(self, timings: list[int]) -> None:
        """Hear a signal of the emitter."""
        if self.ir_lost or not self._socket.physical_on:
            LOGGER.debug("%s hears nothing", self.spec.device_id)
            return
        frame = Kelon168Command.from_raw_timings(timings)
        self.last_frame = frame
        was_on = self.power
        self.last_outcome = self._carry_out(frame)
        if self.power and not was_on:
            self._start_warmup()
        elif not self.power:
            self._end_warmup()
        self._draw()

    def _carry_out(self, frame: Kelon168Command | None) -> IrFrameOutcome:
        if frame is None:
            return IrFrameOutcome.NOT_RECOGNISED
        if not frame.power:
            if self.ignores_off:
                return IrFrameOutcome.OFF_IGNORED
            self.power = False
            return IrFrameOutcome.APPLIED
        if not self.display_on:
            self.display_on = True
            return IrFrameOutcome.DISPLAY_LIT
        if frame.action is Kelon168Action.LIGHT:
            self.display_on = False
            return IrFrameOutcome.APPLIED
        self.power = True
        self.mode, self.temperature, self.fan = frame.mode, frame.temperature, frame.fan
        return IrFrameOutcome.APPLIED

    @callback
    def _socket_changed(self) -> None:
        """Turn the unit off when its socket is cut."""
        if not self._socket.physical_on and self.power:
            self.power = False
            self._end_warmup()
            self._draw()

    def _start_warmup(self) -> None:
        """Draw only the little of waking up for the warm-up, if it has one."""
        if self.warmup_seconds > 0:
            self._unsub_warmup = async_call_later(
                self._hass, self.warmup_seconds, self._warmed_up
            )

    def _end_warmup(self) -> None:
        if self._unsub_warmup:
            self._unsub_warmup()
            self._unsub_warmup = None

    @callback
    def _warmed_up(self, _now: datetime) -> None:
        self._unsub_warmup = None
        self._draw()

    def _draw(self) -> None:
        """Draw the power of the state from the socket; tell the listeners."""
        state = self.state
        idle = self.idle and state in ("heat", "cool")
        key = "wake" if self._unsub_warmup else "idle" if idle else state
        self._socket.set_power(IR_AC_POWER_W[key])
        self._changed()

    def _changed(self) -> None:
        for listener in list(self._listeners):
            listener()
