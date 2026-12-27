"""A small stand-in for the CodeV.Application COM object.

It reproduces the behaviours the server relies on, so the engine, parsers and
edit logic can be tested without CODE V or a licence:

- errors and warnings arrive as events on the handler, not as exceptions
- an invalid expression returns the previous value (stale) plus an error event
- reading a clear aperture that is not defined returns 0 plus a warning
- StartCodeV can fail, and a licence failure shows up on the first evaluate
- canned listing text (LIS, FIE) can be supplied per command
- ``HANG`` blocks until ``killed`` is set (as ending the process would), then
  fails like a COM call to a dead server; ``SLOW`` takes a moment and succeeds

Everything here is synthetic; nothing is taken from a CODE V installation.
"""

from __future__ import annotations

import copy
import math
import pickle
import re
import threading
import time
from typing import Any

import fake_shapes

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
        self.timeouts_seen: list[int] = []  # CommandTimeout as each Command ran
        self.killed = threading.Event()  # set by a test's stand-in for ending the process
        self.outputs: dict[str, str] = {}
        self.sequence: str | None = None  # the lens as commands, which WRL writes; None makes WRL fail
        self.writes_lens = False  # True: WRL writes the lens as it is, shapes and decenters included
        self.pickups: list[tuple] = []  # (item, coefficient, surface, source item, its coefficient, its surface, scale)
        self.tolerances: list[str] = []
        self.values: dict[str, Any] = {}  # extra database items, keyed by upper-case expression
        self.async_text: str | None = None  # listing an AsyncCommand produces
        self._held: list[str] = []  # warnings CODE V hands over only on the next request
        self.psf_edge: dict[int, float] = {}  # field number: per cent at the PSF grid's edge, which PSF_1FLD warns about
        self.psf_calls = 0
        self.on_async = None  # optional callable(text), e.g. to write files a macro would
        self.on_read = None  # optional callable(), run by each IsExecutingCommand read
        self.metric: dict[tuple[int, int], float] = {}  # (zoom, field): what a TOLMONTE metric macro finds
        self.metric_warning: str | None = None  # what that macro warns, handed over on the next request
        self.metric_error = 0.0  # the error flag it sets
        self._macro: dict[str, float] = {}  # Macro-PLUS globals, by upper-case name
        self.real_files = False  # True: SAV writes the lens and RES brings it back
        self.mtf: dict[tuple, float] = {}  # (zoom, field, frequency, azimuth): modulation (default 0.5; below 0 fails)
        # Optional callable(zoom, field, frequency, azimuth, this object): modulation, where it depends on the focus.
        self.mtf_at = None
        # Where the chief ray from an object point meets the image; None: it fails.
        self.project = lambda x, y: (-0.5 * x, -0.5 * y)
        self._ray: dict[str, float] = {}  # the last ray traced
        self.rms: dict[tuple[int, int], float] = {}  # (zoom, field): RMS wavefront (default 0.1; below 0 fails)
        # object, two surfaces of one element, image
        self.surfaces = [
            {"rdy": FLAT, "thi": 1e10, "gla": "", "cir": None},
            {"rdy": 20.0, "thi": 2.0, "gla": "NBK7", "cat": "SCHOTT", "cir": 7.0},
            {"rdy": -20.0, "thi": 48.0, "gla": "", "cir": None},
            {"rdy": FLAT, "thi": 0.0, "gla": "", "cir": None},
        ]
        # Glass name -> catalogs holding it; like CODE V, a bare name means the first.
        self.catalogs = {"NBK7": ["SCHOTT"], "HF1": ["CDGM", "NHG"], "OLD1": ["SCHOTT"], "517642": ["SCHOTT"]}
        self.glass_warnings: dict[str, str] = {}  # glass name -> what CODE V says whenever it is entered
        self.lens_warnings: list[str] = []  # what CODE V says each time the lens is restored
        self.title = "Fake test lens"
        self.stop = 1
        # System data. Vignetting is kept per field number and, as in CODE V,
        # does not follow a change of fields.
        self.field_type = "ANG"
        self.fx = [0.0, 0.0, 0.0]
        self.fy = [0.0, 14.0, 20.0]
        self.fw = [1.0, 1.0, 1.0]
        self.vig = {"VUY": [0.0, -0.01, 0.16], "VLY": [0.0, 0.07, 0.24], "VUX": [0.0, 0.0, 0.0], "VLX": [0.0, 0.0, 0.0]}
        self.set_vig: dict[str, list[float]] | None = None  # factors SET VIG finds; default: a little clipping
        self.wl = [656.3, 546.1, 486.1]
        self.wtw = [1.0, 2.0, 1.0]
        self.ref = 2
        self.pupil = ("FNO", 4.5)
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

    @property
    def FieldCount(self) -> int:  # noqa: N802
        return len(self.fy)

    @property
    def WavelengthCount(self) -> int:  # noqa: N802
        return len(self.wl)

    PUPIL_FROM_FNO = 50.0  # fake EFL used to relate EPD, FNO and NA

    def _pupil_values(self) -> dict:
        kind, v = self.pupil
        epd = {"EPD": v, "FNO": self.PUPIL_FROM_FNO / v if v else 0.0, "NA": self.PUPIL_FROM_FNO * 2 * v,
               "NAO": 0.0}[kind]
        fno = self.PUPIL_FROM_FNO / epd if epd else 0.0
        return {"EPD": epd, "FNO": fno, "NA": 1 / (2 * fno) if fno else 0.0, "NAO": v if kind == "NAO" else 0.0}

    def _system_item(self, e: str) -> Any:
        prefixes = {"ANG": "AN", "OBJ": "OB", "IMG": "IM", "RIH": "RI"}
        if e == "(TYP FLD)":
            return self.field_type
        if e in ("(REF)", "(REF Z1)"):
            return float(self.ref)
        if e == "(DIM)":
            return "M"
        if m := re.fullmatch(r"\((EPD|FNO|NA|NAO)(?: Z1)?\)", e):
            return self._pupil_values()[m.group(1)]
        if m := re.fullmatch(r"\((X|Y)(AN|OB|IM|RI) F(\d+)\)", e):
            k = int(m.group(3)) - 1
            if m.group(2) == prefixes[self.field_type] and 0 <= k < len(self.fy):
                return (self.fx if m.group(1) == "X" else self.fy)[k]
            return None
        if m := re.fullmatch(r"\((WTF) F(\d+)\)", e):
            k = int(m.group(2)) - 1
            return self.fw[k] if 0 <= k < len(self.fw) else None
        if m := re.fullmatch(r"\((VUY|VLY|VUX|VLX) F(\d+)\)", e):
            k = int(m.group(2)) - 1
            values = self.vig[m.group(1)]
            return values[k] if 0 <= k < len(values) else 0.0
        if m := re.fullmatch(r"\((WL|WTW) W(\d+)\)", e):
            k = int(m.group(2)) - 1
            values = self.wl if m.group(1) == "WL" else self.wtw
            return values[k] if 0 <= k < len(values) else None
        return None

    def _system_command(self, up: str) -> bool:
        types = {"AN": "ANG", "OB": "OBJ", "IM": "IMG", "RI": "RIH"}
        nums = lambda s: [float(v) for v in s.split()]  # noqa: E731
        if m := re.fullmatch(r"(X|Y)(AN|OB|IM|RI) ([-\d.E ]+)", up):
            values = nums(m.group(3))
            if m.group(1) == "Y":
                if len(values) != len(self.fy) or types[m.group(2)] != self.field_type:
                    self.fx = [0.0] * len(values)  # entering one sets the other to zero
                    if len(values) != len(self.fy):
                        self.fw = [1.0] * len(values)
                self.fy = values
            else:
                self.fx = values
            self.field_type = types[m.group(2)]
            self._events.OnCodeVWarning("Warning: Field specifications have been changed - check your vignetting")
            return True
        if m := re.fullmatch(r"WTF ([-\d. ]+)", up):
            self.fw = nums(m.group(1))
            return True
        if up == "SET VIG":
            self.vig = self.set_vig or {k: [0.05 * i for i in range(len(self.fy))] for k in self.vig}
            return True
        if m := re.fullmatch(r"(VUY|VLY|VUX|VLX) ([-\d. ]+)", up):
            self.vig[m.group(1)] = nums(m.group(2))
            return True
        if m := re.fullmatch(r"WL ([\d. ]+)", up):
            self.wl = nums(m.group(1))
            self.wtw = [1.0] * len(self.wl)
            self.ref = min(self.ref, len(self.wl))
            return True
        if m := re.fullmatch(r"WTW ([\d. ]+)", up):
            self.wtw = nums(m.group(1))
            return True
        if m := re.fullmatch(r"REF (\d+)", up):
            self.ref = int(m.group(1))
            return True
        if m := re.fullmatch(r"(EPD|FNO|NA|NAO) ([\d.]+)", up):
            self.pupil = (m.group(1), float(m.group(2)))
            return True
        return False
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

    def _release_held(self) -> None:
        held, self._held = self._held, []
        for text in held:
            self._events.OnCodeVWarning(text)

    def EvaluateExpression(self, expression: str) -> Any:  # noqa: N802
        self._release_held()
        self._async_output = ""  # like CODE V, a request replaces CommandOutput
        e = expression.strip().upper()
        if e == "(NUM S)":
            self._last = float(len(self.surfaces))
            return self._last
        if e in self.values:
            self._last = self.values[e]
            return self._last
        if e in self._ray:
            self._last = self._ray[e]
            return self._last
        if e in self._macro:
            self._last = self._macro[e]
            return self._last
        if e.endswith(" Z1)") and e[:-4] + ")" in self.values:  # zoom 1 of a value that is not zoomed
            self._last = self.values[e[:-4] + ")"]
            return self._last
        if e == "(CVV)":
            if self._licence_error:
                self._events.OnLicenseError("Cannot connect to license server")
                return self._last
            return self.CodeVVersion
        value: Any = None
        if m := re.fullmatch(r"\((HMY) (S\w+) Z1\)", e):
            value = self._pupil_values()["EPD"] / 2  # the paraxial marginal ray, as if collimated up to the stop
        elif m := re.fullmatch(r"\((RDY|THI|GLA|CIR|REX|REY|ELX|ELY) (S\w+)(?: Z1)?\)", e):
            try:
                s = self.surfaces[self._surface(m.group(2))]
            except (IndexError, ValueError):
                s = None
            if s is not None:
                key = m.group(1).lower()
                if key in ("cir", "rex", "rey", "elx", "ely") and s.get(key) is None:
                    self._events.OnCodeVWarning("Warning: Aperture has not been defined")
                    return 0.0
                value = s[key]
        elif m := re.fullmatch(r"\(GLA CAT (S\w+)(?: Z1)?\)", e):
            value = self.surfaces[self._surface(m.group(1))].get("cat", "")
        elif re.fullmatch(r"\(TYP SOL (THI|CUY) S\w+\)", e):
            value = ""
        elif e.startswith("RMSSPOT("):
            value = 0.01
        elif (m := re.fullmatch(r"\((RMD|SD) (S\w+) Z\d+\)", e)) or (m := re.fullmatch(r"\((RMD) (S\w+)\)", e)):
            value = self.surfaces[self._surface(m.group(2))].get(m.group(1).lower(), {"RMD": "REFR", "SD": 5.0}[m.group(1)])
        elif m := re.fullmatch(r"\((MAP|ET) (S\w+) Z\d+\)", e):
            value = self._map(m.group(2)) if m.group(1) == "MAP" else self._et(self._surface(m.group(2)))
        elif m := re.fullmatch(r"\((TYP SUR|TYP DEC|TYP GRN) (S\w+)\)", e):
            value = self.surfaces[self._surface(m.group(2))].get(m.group(1).lower(), "SPH" if m.group(1) == "TYP SUR" else "")
        elif m := re.fullmatch(r"\(CIR EDG (S\w+)\)", e):
            s = self.surfaces[self._surface(m.group(1))]
            if s.get("edg") is None:  # like CODE V, the clear aperture's value with a warning
                self._events.OnCodeVWarning("Warning: Aperture has not been defined")
            value = s.get("edg") or s.get("cir") or 0.0
        elif m := re.fullmatch(r"SAGF\((\d+),(\d+),0,([\d.E+-]+)\)", e):
            value = self._sag(int(m.group(1)), float(m.group(3)))
        elif m := re.fullmatch(r"\((ADX|ADY) (S\w+)\)", e):
            value = self.surfaces[self._surface(m.group(2))].get(m.group(1).lower(), 0.0)
        elif re.fullmatch(r"\(POS Z\d+\)", e):
            value = 1.0
        elif e == "(OAL Z1)":
            value = sum(s["thi"] for s in self.surfaces[1:-2])
        elif e == "(OAL S1..I Z1)":
            value = sum(s["thi"] for s in self.surfaces[1:-1])
        elif e == "(IMD Z1)":
            value = self.surfaces[-2]["thi"]
        elif e == "(RED Z1)":
            value = 0.0
        elif e in ("(EFL)", "(EFL Z1)"):
            value = 50.0
        elif e == "(TIT)":
            value = self.title
        elif e == "(AFC)":
            value = 0.0
        elif e == "(CA)":
            value = 1.0  # user apertures are in use (CA YES)
        elif e == "(ADM)":
            value = "MR"
        elif e == "(STO)":
            value = float(self.stop)
        if value is None:
            value = self._system_item(e)
        if value is None:
            # CODE V reports the error as an event and hands back a stale value.
            self._events.OnCodeVError("Error: Invalid data")
            return self._last
        self._last = value
        return value

    def _map(self, qualifier: str) -> float:
        """The clear semi-diameter in use: a user aperture, else the ray footprint."""
        s = self.surfaces[self._surface(qualifier)]
        return s["cir"] if s.get("cir") is not None else s.get("sd", 5.0)

    def _sag(self, surface: int, height: float) -> float | None:
        """Sag of a sphere; None (an error, as in CODE V) beyond its radius. A surface may bring its own ``sag``."""
        s = self.surfaces[surface]
        if "sag" in s:
            return s["sag"](height)
        r = s["rdy"]
        if abs(r) >= 1e10:
            return 0.0
        return None if height > abs(r) else r - math.copysign(math.sqrt(r * r - height * height), r)

    def _et(self, k: int) -> float:
        """Each surface at its own ray footprint, whatever the apertures."""
        a, b = self.surfaces[k], self.surfaces[k + 1]
        return a["thi"] - self._sag(k, a.get("sd", 5.0)) + self._sag(k + 1, b.get("sd", 5.0))

    def MTF_1FLD(self, *args: Any) -> Any:  # noqa: N802
        value = self.mtf_at(*args[:4], self) if self.mtf_at else self.mtf.get(tuple(args[:4]), 0.5)
        return {"Result": -1.0 if value < 0 else 0.0, "Output": [value, 0.0, 0.0, 0.9]}.__getitem__

    def RAYRSI(self, zoom: int, wavelength: int, field: int, reference: int, ray: list[float]) -> float:  # noqa: N802
        """The chief ray of a field, from the object as heights. The position on a surface is then a database item."""
        x, y = self.fx[field - 1], self.fy[field - 1]
        end = self.project(x, y)
        if end is None:
            return 3.0  # the surface it fails at
        self._ray = {"(X S0)": x, "(Y S0)": y, "(X SI)": end[0], "(Y SI)": end[1]}
        return 0.0

    def RMS_1FLD(self, *args: Any) -> Any:  # noqa: N802
        self._release_held()
        value = self.rms.get((args[0], args[1]), 0.1)
        return {"Result": -1.0 if value < 0 else 0.0, "Output": [value, 0.0, 0.0, 0.0, 0.67, 546.1]}.__getitem__

    def PSF_1FLD(self, *args: Any) -> Any:  # noqa: N802
        self._release_held()
        self.psf_calls += 1
        if args[1] in self.psf_edge:  # like CODE V, handed over only on the next request
            self._held.append(f"Warning: energy levels as great as {self.psf_edge[args[1]]:5.1f}% at the edge of the\r\n"
                              f"         PSF grid for field {args[1]}")
        return {"Result": 0.0, "Output": [0.0] * 7 + [0.6]}.__getitem__

    LENS = ("surfaces", "title", "stop", "field_type", "fx", "fy", "fw", "vig", "wl", "wtw", "ref", "pupil", "values",
            "mtf", "rms", "outputs", "psf_edge", "ZoomCount", "pickups", "tolerances")

    def _lens(self) -> dict[str, Any]:
        return copy.deepcopy({k: getattr(self, k) for k in self.LENS})

    # -- commands -----------------------------------------------------------

    def Command(self, text: str) -> str:  # noqa: N802
        self._release_held()
        self.commands.append(text)
        self.timeouts_seen.append(self.CommandTimeout)
        up = text.strip().upper()
        if up == "HANG":
            self.killed.wait(30)
            raise OSError("(-2147023170, 'The remote procedure call failed.', None, None)")
        if up == "SLOW":
            time.sleep(1.5)
            return "Command End:\r\n"
        if up == "WARNLATE":
            # Like CODE V: the call's last warning is held until the next request.
            self._events.OnCodeVWarning("Warning: first")
            self._held.append("Warning: held back")
            return "Command End:"
        if up in self.outputs:
            return self.outputs[up]
        if m := re.fullmatch(r"THI (S\w+) (-?[\d.]+(?:E-?\d+)?)", up):
            self.surfaces[self._surface(m.group(1))]["thi"] = float(m.group(2))
            return "Command End:\r\n"
        if m := re.fullmatch(r"GLA (S\w+) (\S+)", up):
            s = self.surfaces[self._surface(m.group(1))]
            if s.get("rmd") == "REFL":  # a mirror has the medium before it on both sides
                s["rmd"] = "REFR"
                self._events.OnCodeVWarning("Warning: RMD has been changed to REFR")
            return self._enter_glass(s, m.group(2))
        if m := re.fullmatch(r"RMD (S\w+) (REFL|REFR)", up):
            k = self._surface(m.group(1))
            if not self.surfaces[k].get("glass_pickup"):  # else ignored without a word
                self.surfaces[k]["rmd"] = m.group(2)
                if m.group(2) == "REFL":
                    self.surfaces[k].update({key: self.surfaces[k - 1].get(key, "") for key in ("gla", "cat")})
            return "Command End:\r\n"
        if up.startswith("SAV "):
            # Write the file, as CODE V does, so snapshot code can see it.
            path = text.strip()[4:].strip().strip('"')
            with open(path, "wb") as fh:
                fh.write(pickle.dumps(self._lens()) if self.real_files else b"fake lens")
            return "Command End:\r\n"
        if up.startswith("WRL ") and (self.sequence is not None or self.writes_lens):
            with open(text.strip()[4:].strip().strip('"'), "w", encoding="utf-8") as fh:
                fh.write(self.sequence if self.sequence is not None else self._write())
            return "Command End:\r\n"
        if up.startswith("RES "):
            for warning in self.lens_warnings:
                self._events.OnCodeVWarning(warning)
            if self.real_files:
                with open(text.strip()[4:].strip().strip('"'), "rb") as fh:
                    self.__dict__.update(pickle.loads(fh.read()))
            return "Command End:\r\n"
        if up == "PIM NO" or up.startswith("DEL SOL "):
            self.values = {k: v for k, v in self.values.items() if not k.startswith("(TYP SOL ") or (
                v != "PIM" if up == "PIM NO" else k[9:-1] != up[8:])}
            return "Command End:\r\n"
        if up.startswith("GBL "):
            return "Command End:\r\n"
        if m := re.fullmatch(r"(\^\w+(?:\(\d+\))?) == (.+)", up):
            self._macro[m.group(1)] = 0.0 if m.group(2) == "0" else 1.0
            return "Command End:\r\n"
        if up.startswith("IN CV_MACRO:TOL") and self.metric:
            self._macro.update({f"^IMAGQUAL({z},{f})": v for (z, f), v in self.metric.items()})
            self._macro["^ERROR"] = self.metric_error
            if self.metric_warning:
                self._held.append(self.metric_warning)
            return "Command End:\r\n"
        if (done := fake_shapes.command(self, up)) is not None:
            return done
        if self._system_command(up):
            return "Command End:\r\n"
        if up == "LIS" and "LIS" not in self.outputs:
            kind, v = self.pupil
            return f"     Fake test lens\r\n\r\nSPECIFICATION DATA\r\n   {kind:<6}{v:>12.5f}\r\n   DIM             MM\r\n"
        if up.startswith("WARN"):
            self._events.OnCodeVWarning("Warning: something to note")
            return "Command End:\r\n"
        self._events.OnCodeVError("Error: Invalid command")
        return "Error: Invalid command\r\nCommand End:\r\n"

    def _write(self) -> str:
        return fake_shapes.written(self)

    def _enter_glass(self, surface: dict, text: str) -> str:
        name, _, cat = text.partition("_")
        name = name.strip("'")
        known = self.catalogs.get(name, [])
        if m := re.fullmatch(r"0*(\d{1,6})\.(\d{1,6})", text):
            # A fictitious glass: read back padded to six digits, and a leading zero is lost.
            surface.update(gla=f"{m.group(1):0<6}.{m.group(2):0<6}", cat="")
        elif m := re.fullmatch(r"(\d+\.\d*?)0*:(\d+\.\d*?)0*", text):
            surface.update(gla=f"{m.group(1)}:{m.group(2)}", cat="")
        elif name == "AIR" or ":" in name:
            surface.update(gla="" if name == "AIR" else name, cat="")
        elif text.startswith("'"):
            surface.update(gla=f"'{name}'", cat="PRIVATE")  # defined in the lens itself; read back in quotes
        elif known and (not cat or cat in known):
            surface.update(gla=name, cat=cat or known[0])
            if name in self.glass_warnings:
                self._events.OnCodeVWarning(self.glass_warnings[name])
        else:
            self._events.OnCodeVError(f"Error: {name} is not in the {cat} catalog")
        return "Command End:\r\n"

    def AsyncCommand(self, text: str) -> None:  # noqa: N802
        self.commands.append(text)
        # Like CODE V, reject a constraint keyword it does not accept, and run on.
        for word in re.findall(r";\s*(BFL)\b", text.upper()):
            self._events.OnCodeVError(f"Error: Invalid constraint {word}")
        if self.on_async is not None:
            self.on_async(text)
        self._executing_until = time.monotonic() + self.async_seconds
        self._async_output = self.async_text if self.async_text is not None else f"finished: {text}"

    @property
    def IsExecutingCommand(self) -> bool:  # noqa: N802
        if self.on_read is not None:
            self.on_read()
        return time.monotonic() < self._executing_until

    def Wait(self, ms: int) -> int:  # noqa: N802
        # While a macro such as TOLMONTE runs, CODE V ignores the limit.
        while time.monotonic() < self._executing_until:
            time.sleep(0.01)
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
