"""A small stand-in for the CodeV.Application COM object.

It reproduces the behaviours the server relies on, so the engine, parsers and
edit logic can be tested without CODE V or a licence:

- errors and warnings arrive as events on the handler, not as exceptions
- an invalid expression returns the previous value (stale) plus an error event
- reading a clear aperture that is not defined returns 0 plus a warning
- StartCodeV can fail, and a licence failure shows up on the first evaluate
- canned listing text (LIS, FIE) can be supplied per command

Everything here is synthetic; nothing is taken from a CODE V installation.
"""

from __future__ import annotations

import re
import time
from typing import Any

FLAT = 1e18


class FakeCodeV:
    def __init__(
        self,
        handler_cls: type,
        *,
        start_error: Exception | None = None,
        licence_error: bool = False,
        async_seconds: float = 0.0,
    ) -> None:
        self._events = handler_cls()
        self._start_error = start_error
        self._licence_error = licence_error
        self.async_seconds = async_seconds
        self.StartingDirectory: str | None = None
        self.MaxTextBufferSize = 0
        self.CommandTimeout = 0
        self.CodeVVersion = "fake 0.1"
        self.started = False
        self.stopped = False
        self.commands: list[str] = []
        self.outputs: dict[str, str] = {}
        self.values: dict[str, Any] = {}  # extra database items, keyed by upper-case expression
        self.async_text: str | None = None  # listing an AsyncCommand produces
        # object, two surfaces of one element, image
        self.surfaces = [
            {"rdy": FLAT, "thi": 1e10, "gla": "", "cir": None},
            {"rdy": 20.0, "thi": 2.0, "gla": "NBK7", "cir": 7.0},
            {"rdy": -20.0, "thi": 48.0, "gla": "", "cir": None},
            {"rdy": FLAT, "thi": 0.0, "gla": "", "cir": None},
        ]
        self.stop = 1
        self._last: Any = 0.0
        self._executing_until = 0.0
        self._async_output = ""

    # -- session ----------------------------------------------------------

    def StartCodeV(self) -> None:  # noqa: N802 (COM names)
        if self._start_error is not None:
            raise self._start_error
        self.started = True

    def StopCodeV(self) -> None:  # noqa: N802
        self.started = False
        self.stopped = True

    @property
    def SurfaceCount(self) -> int:  # noqa: N802
        return len(self.surfaces)

    FieldCount = 3
    WavelengthCount = 3
    ZoomCount = 1

    @property
    def StopSurface(self) -> int:  # noqa: N802
        return self.stop

    # -- expressions --------------------------------------------------------

    def _surface(self, qualifier: str) -> int:
        last = len(self.surfaces) - 1
        if qualifier == "SO":
            return 0
        if qualifier == "SI":
            return last
        k = int(qualifier[1:])
        if not 0 <= k <= last:
            raise IndexError(k)
        return k

    def EvaluateExpression(self, expression: str) -> Any:  # noqa: N802
        e = expression.strip().upper()
        if e in self.values:
            self._last = self.values[e]
            return self._last
        if e == "(CVV)":
            if self._licence_error:
                self._events.OnLicenseError("Cannot connect to license server")
                return self._last
            return self.CodeVVersion
        value: Any = None
        if m := re.fullmatch(r"\((RDY|THI|GLA|CIR) (S\w+)\)", e):
            try:
                s = self.surfaces[self._surface(m.group(2))]
            except (IndexError, ValueError):
                s = None
            if s is not None:
                key = m.group(1).lower()
                if key == "cir" and s["cir"] is None:
                    self._events.OnCodeVWarning("Warning: Aperture has not been defined")
                    return 0.0
                value = s[key]
        elif e == "(EFL)":
            value = 50.0
        elif e == "(TIT)":
            value = "Fake test lens"
        elif e == "(AFC)":
            value = 0.0
        elif e == "(ADM)":
            value = "MR"
        elif e == "(STO)":
            value = float(self.stop)
        if value is None:
            # CODE V reports the error as an event and hands back a stale value.
            self._events.OnCodeVError("Error: Invalid data")
            return self._last
        self._last = value
        return value

    # -- commands -----------------------------------------------------------

    def Command(self, text: str) -> str:  # noqa: N802
        self.commands.append(text)
        up = text.strip().upper()
        if up in self.outputs:
            return self.outputs[up]
        if m := re.fullmatch(r"THI (S\w+) (-?[\d.]+(?:E-?\d+)?)", up):
            self.surfaces[self._surface(m.group(1))]["thi"] = float(m.group(2))
            return "Command End:\r\n"
        if up.startswith("SAV "):
            # Write the file, as CODE V does, so snapshot code can see it.
            path = text.strip()[4:].strip().strip('"')
            with open(path, "wb") as fh:
                fh.write(b"fake lens")
            return "Command End:\r\n"
        if up.startswith("RES "):
            return "Command End:\r\n"
        if up.startswith("WARN"):
            self._events.OnCodeVWarning("Warning: something to note")
            return "Command End:\r\n"
        self._events.OnCodeVError("Error: Invalid command")
        return "Error: Invalid command\r\nCommand End:\r\n"

    def AsyncCommand(self, text: str) -> None:  # noqa: N802
        self.commands.append(text)
        # Like CODE V, reject a constraint keyword it does not accept, and run on.
        for word in re.findall(r";\s*(BFL)\b", text.upper()):
            self._events.OnCodeVError(f"Error: Invalid constraint {word}")
        self._executing_until = time.monotonic() + self.async_seconds
        self._async_output = self.async_text if self.async_text is not None else f"finished: {text}"

    @property
    def IsExecutingCommand(self) -> bool:  # noqa: N802
        return time.monotonic() < self._executing_until

    def Wait(self, ms: int) -> int:  # noqa: N802
        time.sleep(max(0.0, min(ms / 1000.0, self._executing_until - time.monotonic())))
        return 0

    @property
    def CommandOutput(self) -> str:  # noqa: N802
        return self._async_output

    def StopCommand(self) -> None:  # noqa: N802
        self._executing_until = 0.0


class Factory:
    """Builds a fresh FakeCodeV per start and remembers each one."""

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.instances: list[FakeCodeV] = []

    def __call__(self, handler_cls: type) -> FakeCodeV:
        fake = FakeCodeV(handler_cls, **self.kwargs)
        self.instances.append(fake)
        return fake

    @property
    def last(self) -> FakeCodeV:
        return self.instances[-1]
