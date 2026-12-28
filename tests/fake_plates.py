"""A stand-in for CODE V's test plate fitting (TES), and what the real one does without asking:

- it refuses to start without the records that a run of AUT leaves
- it fits every variable radius but those named in SKI, an asphere's too, and a zoomed one at position 1 only
- between two fits it runs AUT, which moves the radii that are still free
- it takes back a fit that costs too much, and does not try that surface again, so radii can be left on no plate
"""

from __future__ import annotations

import re
from pathlib import Path

from fake_zoom import DONE, ZoomCodeV

MM = {"M": 1.0, "C": 10.0, "I": 25.4}
DRIFT = 1.001  # what a run of AUT does to a free radius


class PlateCodeV(ZoomCodeV):
    LENS = (*ZoomCodeV.LENS, "records", "spot")

    def __init__(self, handler_cls: type, **kwargs) -> None:
        super().__init__(handler_cls, **kwargs)
        self.records = False
        self.costs: dict[int, float] = {}  # surface -> the error function its plate would give, which TES refuses
        self.refuses_once = False  # True: what TES refused it accepts the next time
        self.spot = 0.010
        self.spot_after = 0.010  # once any radius is on a plate
        self.unit = "M"
        self.lists_read: list[str] = []

    def EvaluateExpression(self, expression: str):  # noqa: N802
        if expression.strip().upper().startswith("RMSSPOT("):
            return self.spot
        if expression.strip().upper() == "(DIM)":
            return self.unit
        return super().EvaluateExpression(expression)

    def Command(self, text: str) -> str:  # noqa: N802
        up = text.strip().upper()
        if up.startswith("AUT;"):
            self.commands.append(text)
            self.records = True
            self._drift(set())
            return " CYCLE NUMBER 0:\n ERR. F.  =   100.0\n" + DONE
        if up.startswith("TES;"):
            self.commands.append(text)
            return self._fit(text)
        return super().Command(text)

    def _free(self) -> list[int]:
        return [int(base[5:]) for base, codes in self.codes.items() if base.startswith("CCY S") and codes[0] != 100]

    def _set(self, surface: int, radius: float) -> None:
        self.surfaces[surface]["rdy"] = radius
        for item, _, to, _, _, origin, scale in self.pickups:
            if item == "RDY" and origin == surface:
                self.surfaces[to]["rdy"] = scale * radius

    def _drift(self, skipped: set[int]) -> None:
        for s in self._free():
            self._set(s, self.surfaces[s]["rdy"] * DRIFT)

    def _fit(self, text: str) -> str:
        if not self.records:
            self._events.OnCodeVError("Error: Optimization records for this system not found - run AUTO first")
            return DONE
        words = [w.strip() for w in text.split(";")]
        skipped = {int(w[5:]) for w in words if re.fullmatch(r"SKI S\d+", w)}
        listed = Path(next(w for w in words if w.startswith("IN "))[4:-1]).read_text(encoding="utf-8")
        self.lists_read.append(listed)
        head, *rows = [line for line in listed.splitlines() if line.strip()]
        size = MM[head.split()[1][0]] / MM[self.unit]
        plates = [float(row) * size for row in rows if row != "END"]
        out, refused = ["     System saved in file 'tes1.len'"], set()
        for number in range(1, 40):
            free = [s for s in self._free() if s not in skipped | refused]
            if not free:
                break
            s = min(free, key=lambda k: abs(self.surfaces[k]["rdy"]))
            was = self.surfaces[s]["rdy"]
            plate = min(plates, key=lambda p: abs(1 / p - 1 / abs(was))) * (1 if was > 0 else -1)
            out += [f"    PASS NUMBER {number:2}", "              SURFACES FIT", "         NUMBER     TEST PLATE (radius)",
                    f"            {s:2}{plate:15.8f}", "TES> AUT", f"      ERROR FUNCTION = {self.costs.get(s, 100.0):20.8f}"]
            if s in self.costs:
                refused.add(s)
                out += ["    File tes1.len has been restored", '    Lens title: "Synthetic"', "", "    Error function:  0.1000000E+03"]
                if self.refuses_once:
                    del self.costs[s]
                continue
            self._set(s, plate)
            self.codes[f"CCY S{s}"] = [100]
            self.spot = self.spot_after
            self._drift(skipped)
        return "\n".join([*out, "      ERROR FUNCTION =          100.00000000"]) + "\n" + DONE
