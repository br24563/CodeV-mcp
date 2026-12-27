"""A stand-in for CODE V that traces paraxial rays and has its reverse macro, with the faults the real one has.

The lens is a list of thin refracting surfaces, so every ray is linear in the
object point and the point in the stop. That is enough for codev_mcp.reverse to
prove a reversal, and to see it fail when the macro gets something wrong.
"""

from __future__ import annotations

import math
import re
from typing import Any

from fake_codev import FakeCodeV

INDEX = {"AIR": 1.0, "NBK7_SCHOTT": 1.5, "F2_SCHOTT": 1.6}
INFINITE = 1e10


class ReversibleCodeV(FakeCodeV):
    LENS = (*FakeCodeV.LENS, "lens", "afocal", "extra")

    def __init__(self, handler_cls: type, **kwargs: Any) -> None:
        super().__init__(handler_cls, **kwargs)
        self.real_files = True
        self.afocal = False
        self.extra: list[str] = []  # statements after the surfaces: tolerances, pickups
        self.macro_fault = None  # optional callable(this object), run after the macro has turned the lens round
        self.macro_says = "System has been reversed."
        # radius, thickness, medium behind, and the statements under the surface
        self.lens = [
            {"r": 0.0, "t": 1e11, "g": "AIR", "s": []},
            {"r": 40.0, "t": 5.0, "g": "NBK7_SCHOTT", "s": ["CCY 0", "CIR 9.0"]},
            {"r": -60.0, "t": 3.0, "g": "F2_SCHOTT", "s": ["THC 0", "ASP", "K -0.5", "A 0.1e-6; B 0.0"]},
            {"r": -50.0, "t": 0.0, "g": "AIR", "s": ["STO", "PIM"]},
            {"r": 0.0, "t": 0.5, "g": "AIR", "s": ["THC 0"]},
        ]
        self.field_type, self.fx, self.fy, self.fw = "ANG", [0.0, 0.0], [0.0, 5.0], [1.0, 2.0]
        self.vig = {"VUY": [0.0, 0.2], "VLY": [0.0, 0.1], "VUX": [0.0, 0.0], "VLX": [0.0, 0.0]}
        self.pupil = ("EPD", 10.0)
        self.focus()

    def focus(self) -> None:
        """Move the image to the paraxial focus, half a unit of which is defocus."""
        ys, us = self._ray_of(0.0, 1.0)
        self.lens[-2]["t"] = -ys[-2] / us[-2] - self.lens[-1]["t"]

    # -- light ----------------------------------------------------------------

    @property
    def SurfaceCount(self) -> int:  # noqa: N802
        return len(self.lens)

    @property
    def where_stop(self) -> int:
        return next(i for i, s in enumerate(self.lens) if "STO" in s["s"])

    @property
    def infinite(self) -> bool:
        return self.lens[0]["t"] >= INFINITE

    def _through(self, y: float, u: float) -> tuple[list[float], list[float]]:
        """Heights on every surface from the first, and slopes behind it, of a ray that arrives there at y with slope u."""
        ys, us, n = [], [], 1.0
        for i, s in enumerate(self.lens[1:], 1):
            after = INDEX[s["g"]]
            u = (n * u - y * (after - n) * (1 / s["r"] if s["r"] else 0.0)) / after
            ys.append(y)
            us.append(u)
            y, n = y + u * (s["t"] + (self.lens[-1]["t"] if i == len(self.lens) - 2 else 0.0)), after
        return ys, us

    def _ray_of(self, at: float, stop_height: float) -> tuple[list[float], list[float]]:
        """The ray from object height, or with object slope, ``at`` through a height in the stop. All surfaces, S0 first."""
        d, k = self.lens[0]["t"], self.where_stop - 1

        def start(free: float) -> tuple[float, float]:
            return (free, at) if self.infinite else (at + free * d, free)

        zero, one = (self._through(*start(f))[0][k] for f in (0.0, 1.0))
        y, u = start((stop_height - zero) / (one - zero))
        ys, us = self._through(y, u)
        return [at if not self.infinite else y - u * d, *ys], [u, *us]

    def _marginal(self) -> tuple[list[float], list[float]]:
        """The paraxial edge ray from the axis, for the aperture the lens has."""
        ys, us = self._ray_of(0.0, 1.0)
        kind, value = self.pupil
        now = {"EPD": 2 * ys[1], "NAO": us[0], "NA": us[-1], "FNO": us[-1]}[kind]
        scale = (1 / (2 * value) if kind == "FNO" else value) / abs(now)
        return [y * scale for y in ys], [u * scale for u in us]

    def _start_of(self, field: int) -> tuple[float, float]:
        x, y = self.fx[field - 1], self.fy[field - 1]
        return (math.tan(math.radians(x)), math.tan(math.radians(y))) if self.field_type == "ANG" else (x, y)

    def _trace_xy(self, field: int, px: float, py: float) -> list[tuple[list[float], list[float]]]:
        edge = abs(self._marginal()[0][self.where_stop])
        flip = math.copysign(1.0, self._ray_of(0.0, edge)[0][1])  # +Y in the pupil is +Y where the light enters
        return [self._ray_of(a, p * edge * flip) for a, p in zip(self._start_of(field), (px, py))]

    def RAYRSI(self, zoom: int, wavelength: int, field: int, reference: int, ray: list[float]) -> float:  # noqa: N802
        if max(map(abs, ray[:2])) > 1.5:
            return 2.0
        self._last_ray = self._trace_xy(field, *ray[:2])
        return 0.0

    def RAYSIN(self, zoom: int, wavelength: int, x: float, y: float, tan_x: float, tan_y: float) -> float:  # noqa: N802
        """A ray from the plane at surface 1."""
        if max(abs(x), abs(y)) > 20:
            return 1.0
        d = self.lens[0]["t"]
        traced = [(self._through(at, u), at, u) for at, u in ((x, tan_x), (y, tan_y))]
        self._last_ray = [([at - u * d, *ys], [u, *us]) for (ys, us), at, u in traced]
        return 0.0

    def _light_item(self, e: str) -> float | None:
        last = len(self.lens) - 1
        if m := re.fullmatch(r"\(([XYZLMN])(?: R(\d) F(\d+))? S(\d+|I|O)(?: Z1)?\)", e):
            what, r, f, s = m.groups()
            s = {"I": last, "O": 0}.get(s) if s in "IO" else int(s)
            rays = None if r else self._last_ray
            if r:
                v = {k: self.vig[k][int(f) - 1] for k in self.vig}
                p = {"1": (0, 0), "2": (0, 1 - v["VUY"]), "3": (0, v["VLY"] - 1), "4": (1 - v["VUX"], 0), "5": (v["VLX"] - 1, 0)}[r]
                rays = self._trace_xy(int(f), *p)
            if what == "Z":
                return 0.0  # every surface is thin
            if what in "XY":
                return rays["XY".index(what)][0][s]
            slopes = [ray[1][s] for ray in rays]
            return ([*slopes, 1.0]["LMN".index(what)]) / math.hypot(*slopes, 1.0)
        if m := re.fullmatch(r"\(HMY S(\d+) Z1\)", e):
            return self._marginal()[0][int(m[1])]
        if m := re.fullmatch(r"\((EPD|NA|NAO|FNO)(?: Z1)?\)", e):
            ys, us = self._marginal()
            return {"EPD": 2 * abs(ys[1]), "NA": abs(us[-1]), "NAO": abs(us[0]), "FNO": 1 / (2 * abs(us[-1]) or 1e-9)}[m[1]]
        return None

    # -- the session ------------------------------------------------------------

    def EvaluateExpression(self, expression: str) -> Any:  # noqa: N802
        e, last = expression.strip().upper().replace(" SO", " S0"), len(self.lens) - 1
        e = re.sub(r"\bSI\b", f"S{last}", e) if e.startswith("(") else e
        value: Any = self._light_item(e)
        if m := re.fullmatch(r"\((THI|RDY|GLA|RMD) S(\d+)(?: Z1)?\)", e):
            s = self.lens[int(m[2])]
            value = {"THI": s["t"], "RDY": s["r"] or 1e18, "GLA": "" if s["g"] == "AIR" else s["g"], "RMD": "REFR"}[m[1]]
        elif m := re.fullmatch(r"\(TYP SOL (THI|CUY) S(\d+)\)", e):
            value = next((w for w in ("PIM", "UMY") if any(t.split()[w == "UMY":][:1] == [w] for t in self.lens[int(m[2])]["s"])
                          and (w == "PIM") == (m[1] == "THI")), "")
        elif e == "(STO)":
            value = float(self.where_stop)
        elif e == "(AFC)":
            value = float(self.afocal)
        elif m := re.fullmatch(r"\((V[UL][XY]) F(\d+) Z1\)", e):
            value = self.vig[m[1]][int(m[2]) - 1]
        elif e == "(NUM S)":
            value = float(len(self.lens))
        if value is None:
            return super().EvaluateExpression(expression)
        self._release_held()
        self._last = value
        return value

    def Command(self, text: str) -> str:  # noqa: N802
        self._release_held()
        up, end = text.strip().upper(), "Command End:\r\n"
        last = len(self.lens) - 1
        if up.startswith("WRI "):
            items = re.findall(r"\(([A-Z][^()]*)\)", up)
            return " ".join(f"{self.EvaluateExpression(f'({i})'):{'.8g' if 'NUM_TO_STR' in up else '.6g'}}" for i in items) + "\r\n" + end
        if up.startswith("WRL "):
            with open(text.strip()[4:].strip().strip('"'), "w", encoding="utf-8") as fh:
                fh.write(self.written())
            return end
        if up.startswith("IN CV_MACRO:REVERSE_SYSTEM"):
            self.commands.append(text)
            return self._macro_reverse()
        done = True
        if m := re.fullmatch(r"THI S(\w+) (\S+)", up):
            self.lens[self._which(m[1])]["t"] = float(m[2])
        elif m := re.fullmatch(r"(CCY|THC) S(\w+) (-?\d+)", up):
            own = [t for t in self.lens[self._which(m[2])]["s"] if not t.startswith(m[1])]
            self.lens[self._which(m[2])]["s"] = own + ([f"{m[1]} {m[3]}"] if m[3] != "100" else [])
        elif m := re.fullmatch(r"DEL APE S(\d+) CLR", up):
            self.lens[int(m[1])]["s"] = [t for t in self.lens[int(m[1])]["s"] if not re.match(r"CIR [\d.]", t)]
        elif m := re.fullmatch(r"DEL APE S([IO0])", up):
            own = self.lens[self._which(m[1])]
            own["s"] = [t for t in own["s"] if not t.startswith("CIR")]
        elif m := re.fullmatch(r"CIR( EDG)? S([IO0]) (\S+)", up):
            self.lens[self._which(m[2])]["s"].append(f"CIR{m[1] or ''} {float(m[3])}")
        elif up == "PIM NO" or up.startswith("DEL SOL "):
            for s in self.lens:
                s["s"] = [t for t in s["s"] if t != ("PIM" if up == "PIM NO" else t if t.startswith("CUY") else "")]
        elif m := re.fullmatch(r"AFC (YES|NO)", up):
            self.afocal = m[1] == "YES"
        elif m := re.fullmatch(r"(V[UL][XY]) F(\d+) (\S+)", up):
            self.vig[m[1]][int(m[2]) - 1] = float(m[3])
        elif up in ("TEL NO", "WID NO"):
            pass
        elif m := re.fullmatch(r"([XY])(AN|OB) (.+)", up):
            values = [float(v) for v in m[3].split()]
            if len(values) != len(self.fy):
                self.fx, self.fw = [0.0] * len(values), [1.0] * len(values)
                self.vig = {k: (v + [0.0] * len(values))[:len(values)] for k, v in self.vig.items()}
                self.fy = [0.0] * len(values)
            setattr(self, "f" + m[1].lower(), values)
            self.field_type = "ANG" if m[2] == "AN" else "OBJ"
        elif m := re.fullmatch(r"(EPD|NA|NAO|FNO) (\S+)", up):
            self.pupil = (m[1], float(m[2]))
        else:
            done = False
        if not done:
            return super().Command(text)
        self.commands.append(text)
        return end

    def _which(self, name: str) -> int:
        return {"I": len(self.lens) - 1, "O": 0}[name] if name in "IO" else int(name)

    def written(self) -> str:
        prefix = "AN" if self.field_type == "ANG" else "OB"
        numbers = lambda values: " ".join(str(v) for v in values)  # noqa: E731
        lines = ["RDM;LEN", f"TITLE '{self.title}'", f"{self.pupil[0]} {self.pupil[1]}", "DIM M", f"WL {numbers(self.wl)}",
                 f"REF {self.ref}", f"X{prefix} {numbers(self.fx)}", f"Y{prefix} {numbers(self.fy)}", f"WTF {numbers(self.fw)}"]
        lines += [f"{k} {numbers(v)}" for k, v in self.vig.items()]
        for i, s in enumerate(self.lens):
            name = "SO" if i == 0 else "SI" if i == len(self.lens) - 1 else "S"
            lines += [f"{name}    {s['r']} {s['t']} {s['g'] if s['g'] != 'AIR' else ''}".rstrip(), *("  " + t for t in s["s"])]
        return "\n".join([*lines, *(["AFC YES"] if self.afocal else []), "GO", *self.extra, "GO", ""])

    def _macro_reverse(self) -> str:
        if self.macro_says != "System has been reversed.":
            return f"CODE V> out n\r\n    {self.macro_says}\r\nCommand End:\r\n"
        old, last = self.lens, len(self.lens) - 1
        gap = lambda t: t.startswith("THC")  # noqa: E731
        dropped = lambda t: t == "PIM" or t.startswith("CUY")  # noqa: E731
        new = []
        for k in range(last + 1):
            turned = old[last - k]
            statements = [t for t in turned["s"] if not gap(t) and not dropped(t)] if 0 < k < last else []
            statements = [re.sub(r"^A (.+?);", lambda m: f"A {-float(m[1])};", t) for t in statements]
            if 0 < k < last - 1:
                statements += [t for t in old[last - k - 1]["s"] if gap(t)]
            if 0 < k < last and not any(re.match(r"CIR [\d.]", t) for t in statements):
                statements.append("CIR 11.0")  # every default aperture becomes a real one
            behind = old[last - k - 1] if k < last else {"t": 0.0, "g": "AIR"}
            new.append({"r": -turned["r"] if turned["r"] else 0.0, "t": behind["t"], "g": behind["g"], "s": statements})
        for end in (0, -1):  # it leaves these where they were
            new[end]["s"] = [t for t in old[end]["s"] if gap(t) and end or t.startswith("CIR")]
        new[0]["t"] += old[-1]["t"]
        if old[0]["t"] >= INFINITE:
            new[-2]["t"] = 15.45
            self.afocal = True
        self.lens = new
        self.pupil = ("NAO", 0.02)
        self.field_type, self.fy = "OBJ", [1.0] * len(self.fy)
        number = lambda m, g: f"S{last - int(m[1]) - g}"  # noqa: E731
        self.extra = [re.sub(r"S(\d+)", lambda m, t=t: number(m, t.startswith(("DLT", "DLN"))), t)
                      for t in self.extra if not t.startswith("PIK")]
        if self.macro_fault:
            self.macro_fault(self)
        return "CODE V> out n\r\n    System has been reversed.\r\nCommand End:\r\n"
