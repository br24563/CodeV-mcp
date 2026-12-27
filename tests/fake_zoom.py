"""A stand-in for CODE V with zoom positions, and what the real one accepts and silently changes:

- a plain command on a zoomed value sets it at every position; a list of fields drops the positions of the fields
- a value for one position of something that is not zoomed is ignored, with a warning
- entering one position of another kind of aperture changes the kind
- vignetting that is zoomed does not take one factor per field, and SET VIG zooms every factor
- an image solve that is not zoomed acts at position 1 only, and where one acts the value entered is lost
- removing positions down to one leaves values that are not zoomed

``zoomed`` holds every zoomed value under its command ("THI S2"), one entry per
position; the lens itself always has those of position 1.
"""

from __future__ import annotations

import re
from typing import Any

import fake_shapes
from fake_codev import FakeCodeV

DONE = "Command End:\r\n"
ITEM = (r"(?:RDY|THI|GLA|CIR|K|A|SCO|[XYZABC]DE) S\w+(?: C\d+)?|(?:[XY](?:AN|OB)|WTF|V[UL][XY]) F\d+|WTW W\d+"
        r"|EPD|FNO|NA|NAO|REF|STO|PIM|TIT")
CODES = {"CCY": "RDY", "THC": "THI", "GLC": "GLA", "KC": "K", "AC": "A"}


class ZoomCodeV(FakeCodeV):
    LENS = (*FakeCodeV.LENS, "zoomed", "image_solve", "codes")

    def __init__(self, handler_cls: type, **kwargs: Any) -> None:
        super().__init__(handler_cls, **kwargs)
        self.real_files = self.writes_lens = True
        self.zoomed: dict[str, list] = {}
        self.codes: dict[str, list[int]] = {}  # "THC S1" -> one per position, or one for all
        self.image_solve = False
        self.sticks = ""  # a command whose value CODE V does not take, without a word

    # -- one value ------------------------------------------------------------

    def _enter(self, base: str, value: str) -> None:
        """Set a value of the lens as it is, at the position it is at."""
        item, _, at = base.partition(" ")
        number = int(m.group(1)) - 1 if (m := re.fullmatch(r"[FW](\d+)", at)) else None
        if item in ("RDY", "CIR"):
            self.surfaces[self._surface(at)][item.lower()] = float(value) or 1e18
        elif item == "THI":
            self.surfaces[self._surface(at)]["thi"] = float(value)
        elif item == "GLA":
            self._enter_glass(self.surfaces[self._surface(at)], value.upper())
        elif number is not None:
            {"X": self.fx, "Y": self.fy, "WTF": self.fw, "WTW": self.wtw}.get(item if item in ("WTF", "WTW") else item[0],
                                                                             self.vig.get(item))[number] = float(value)
        elif item in ("EPD", "FNO", "NA", "NAO"):
            self.pupil = (item, float(value))
        elif item == "REF":
            self.ref = int(value)
        elif item == "STO":
            self.stop = int(value.lstrip("S"))
        elif item == "PIM":
            self.image_solve = value == "YES"
        elif item == "TIT":
            self.title = value
        else:
            fake_shapes.command(self, f"{base} {value}")

    def _at(self, position: int) -> dict[str, Any]:
        """Turn the lens to a position. Returns what to put back."""
        saved = self._lens()
        for base, values in self.zoomed.items():
            self._enter(base, values[position - 1])
        return saved

    def _focus(self) -> None:
        """The last thickness follows the ones before it wherever the solve acts."""
        last = f"THI S{len(self.surfaces) - 2}"
        solves = self.zoomed.get("PIM", ["YES" if self.image_solve else "NO"])
        for z, on in enumerate(solves, 1):
            if on != "YES":
                continue
            saved = self._at(z)
            image = 50.0 - sum(s["thi"] for s in self.surfaces[1:-2])
            self.__dict__.update(saved)
            if last in self.zoomed:
                self.zoomed[last][z - 1] = repr(image)
            if z == 1:
                self._enter(last, repr(image))

    # -- expressions ------------------------------------------------------------

    def EvaluateExpression(self, expression: str) -> Any:  # noqa: N802
        e = expression.strip().upper()
        if m := re.fullmatch(r"RMSSPOT\((\d+),(\d+),1,0.01\)", e):
            return self._last if self._bad(int(m.group(1))) else 0.01 * int(m.group(1)) + 0.001 * int(m.group(2))
        m = re.fullmatch(r"\((.+?)(?: Z(\d+))?\)", e)
        if not m or e in self.values or m.group(1).startswith("POS"):
            return super().EvaluateExpression(expression)
        position = int(m.group(2) or 1)
        if self._bad(position):
            return self._last
        saved = self._at(position)
        value = self._own(m.group(1))
        if value is None:
            value = super().EvaluateExpression(f"({m.group(1)}{' Z1' if m.group(2) else ''})")
        self.__dict__.update(saved)
        self._last = value
        return value

    def _bad(self, position: int) -> bool:
        if 1 <= position <= self.ZoomCount:
            return False
        self._events.OnCodeVError("Error: Invalid zoom position")
        return True

    def _own(self, item: str) -> Any:
        """Values the stand-in without zoom has at no position, or only without naming one."""
        if item == "EFL":
            return 2.5 * self.surfaces[1]["rdy"] + self.surfaces[1]["thi"] - 2.0
        if item == "TIT":
            return self.title
        if item == "STO":
            return float(self.stop)
        if item == f"TYP SOL THI S{len(self.surfaces) - 2}":
            return "PIM" if self.image_solve else ""
        if m := re.fullmatch(r"([A-Z]+) (S\w+)(?: C(\d+))?", item):
            s = self.surfaces[self._surface(m.group(2))]
            key = (m.group(1), int(m.group(3) or 0))
            if m.group(1) in fake_shapes.DEC:
                return s.get("dec", {}).get(key, 0.0)
            if m.group(1) in ("K", "A", "SCO") and fake_shapes.holds(s, *key):
                return s.get("shape", {}).get(key, 0.0)
        return self._system_item(f"({item})")

    # -- commands -----------------------------------------------------------------

    def Command(self, text: str) -> str:  # noqa: N802
        out = self._zoom_command(text.strip())
        if out is None:
            return super().Command(text)
        self.commands.append(text)
        self._focus()
        return out

    def _zoom_command(self, text: str) -> str | None:
        up, n = text.upper(), self.ZoomCount
        if m := re.fullmatch(r"ZOO (\d+)", up):
            self._keep([min(z, n - 1) for z in range(int(m.group(1)))])
        elif m := re.fullmatch(r"INS Z(\d+)", up):
            k = int(m.group(1)) - 1
            self._keep([*range(k), max(k - 1, 0), *range(k, n)])
        elif m := re.fullmatch(r"DEL Z(\d+)", up):
            self._keep([z for z in range(n) if z != int(m.group(1)) - 1])
        elif up == "ZOO TIT":
            self.zoomed["TIT"] = [self.title] * n
        elif m := re.fullmatch(rf"DEZ ({ITEM})", up):
            self.zoomed.pop(m.group(1), None)
        elif m := re.fullmatch(rf"ZOO ({ITEM}) (.+)", up):
            values = m.group(2).split()
            if len(values) != n:
                self._events.OnCodeVError("Error: Wrong number of zoomed values")
            else:
                self._zoom(m.group(1), values)
        elif m := re.fullmatch(r'TIT Z(\d+) "(.*)"', text, re.IGNORECASE):
            self.zoomed["TIT"][int(m.group(1)) - 1] = m.group(2)
            self.title = self.zoomed["TIT"][0]
        elif m := re.fullmatch(rf"({ITEM}) Z(\d+) (\S+)", up):
            self._one(m.group(1), int(m.group(2)), m.group(3))
        elif m := re.fullmatch(rf"({'|'.join(CODES)}) (S\w+)(?: Z(\d+))? (\d+)", up):
            self._code(f"{m.group(1)} {m.group(2)}", int(m.group(3) or 0), int(m.group(4)))
        elif m := re.fullmatch(rf"({ITEM}) (\S+)", up):
            self._plain(m.group(1), m.group(2))
        elif (m := re.fullmatch(r"(V[UL][XY]|[XY](?:AN|OB)|WTF) .+", up)) and any(b.startswith(m.group(1)) for b in self.zoomed):
            if m.group(1)[0] == "V":
                self._events.OnCodeVError("Error: Zoomed and non-zoomed vignetting cannot be changed with one command")
                return DONE
            self.zoomed = {b: v for b, v in self.zoomed.items() if not b.startswith(m.group(1))}
            return None
        elif m := re.fullmatch(r"DEL (S\d+)", up):
            del self.surfaces[self._surface(m.group(1))]
            self.zoomed.pop(f"THI {m.group(1)}", None)
        elif up == "SET VIG" and n > 1:
            for item in self.vig:
                for f in range(1, len(self.fy) + 1):
                    self._zoom(f"{item} F{f}", [repr(0.01 * z + 0.1 * f) for z in range(1, n + 1)])
        else:
            return None
        return DONE

    def _keep(self, origin: list[int]) -> None:
        for held in (self.zoomed, self.codes):
            for base, values in held.items():
                held[base] = [values[z] for z in origin] if len(values) > 1 else values
        for base, values in self.zoomed.items():
            self._enter(base, values[0])
        self.ZoomCount = len(origin)
        if len(origin) == 1:
            self.zoomed = {}

    def _zoom(self, base: str, values: list[str]) -> None:
        if base[:3] in ("EPD", "FNO", "NA", "NAO"):
            self.zoomed = {b: v for b, v in self.zoomed.items() if b not in ("EPD", "FNO", "NA", "NAO")}
        self.zoomed[base] = list(values)
        self._enter(base, values[0])
        if base == "PIM":
            last = f"THI S{len(self.surfaces) - 2}"
            self.zoomed.setdefault(last, [repr(self.surfaces[-2]["thi"])] * self.ZoomCount)

    def _one(self, base: str, position: int, value: str) -> None:
        if base in ("EPD", "FNO", "NA", "NAO") and base != self.pupil[0]:
            now = self._pupil_values()[base]
            self._zoom(base, [repr(now)] * self.ZoomCount)
        if base not in self.zoomed:
            self._events.OnCodeVWarning("Warning: Parameter is not zoomed")
        elif base != self.sticks:
            self.zoomed[base][position - 1] = value
            if position == 1:
                self._enter(base, value)

    def _plain(self, base: str, value: str) -> None:
        if base in self.zoomed:
            self.zoomed[base] = [value] * self.ZoomCount
        self._enter(base, value)

    def _code(self, base: str, position: int, value: int) -> None:
        item, _, at = base.partition(" ")
        zoomed = f"{CODES[item]} {at}" in self.zoomed
        if position and not zoomed:
            self._events.OnCodeVWarning("Warning: Parameter is not zoomed")
            return
        values = self.codes.get(base, [100])
        if zoomed:
            values = values * self.ZoomCount if len(values) == 1 else values
        self.codes[base] = [value if position in (0, z) else v for z, v in enumerate(values, 1)]

    # -- the lens as commands -------------------------------------------------------

    def _write(self) -> str:
        lines = []
        for base, values in self.codes.items():
            item, _, at = base.partition(" ")
            if item == "GLC":
                lines += [f"GC1 {at} Z{z} {v}" for z, v in enumerate(values * self.ZoomCount if len(values) == 1 else values, 1)]
            else:
                lines.append(f"{'ZOO ' * (len(values) > 1)}{base} {' '.join(map(str, values))}")
        for base, values in self.zoomed.items():
            item, _, at = base.partition(" ")
            if item == "TIT":
                lines += ["ZOO   TIT", *(f'TIT   Z{z} "{v}"' for z, v in enumerate(values, 1))]
            elif item == "GLA":
                lines += [f"ZOO   GL1 {at}", f"      GL1 {at} {' '.join(values)}"]
            elif item == "RDY":
                lines.append(f"ZOO   CUY {at} {' '.join(repr(1 / float(v) if float(v) else 0.0) for v in values)}")
            else:
                lines.append(f"ZOO   {base} {' '.join(values)}")
        head, _, tail = fake_shapes.written(self).rpartition("GO")
        return head + "".join(line + "\n" for line in lines) + "GO" + tail
