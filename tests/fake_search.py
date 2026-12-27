"""A stand-in for CODE V that runs Global Synthesis and TOR, and does what the real one was seen to do:

- solutions are written beside the lens as they are found, numbered after its file name: ``s.len`` gives ``s1.len``, ``s2.len``;
  the lens it started from is ``s0.len``, and an earlier state of a solution is ``s1.1.len``
- the listing goes to the file named by OUT
- a request to stop is not acted on: the call returns when the search ends by itself
- restoring a solution prints its error function
- ``AUT ... CAN`` checks the settings without running
"""

from __future__ import annotations

import pickle
import re
import time
from pathlib import Path
from typing import Any

from fake_codev import FakeCodeV
from test_parsers import _lis
from test_tolerance import _block

DONE = "Command End:\r\n"
GONE = "(-2147023174, 'The RPC server is unavailable.', None, None)"
SIZES = {"DLR": 0.025, "DLT": 0.025, "DSY": 0.025}


def solution(erf: float, radius: float = 20.0, efl: float = 50.0, spread: float = 0.1, rms: float = 0.05, **more: Any) -> dict:
    """What a search finds: ``rms`` is its wavefront error, and ``spread`` what tolerances add to it."""
    return {"erf": erf, "radius": radius, "efl": efl, "spread": spread, "rms": rms, **more}


class SearchCodeV(FakeCodeV):
    LENS = (*FakeCodeV.LENS, "erf", "spread", "sizes", "compensators")

    def __init__(self, handler_cls: type, *, finds: list[dict] = (), seconds: float = 0.0, dies: bool = False,
                 unlicensed: bool = False, dies_opening: str | None = None, **kwargs: Any) -> None:
        super().__init__(handler_cls, **kwargs)
        self.real_files = True
        self.finds, self.seconds, self.dies, self.unlicensed = finds, seconds, dies, unlicensed
        self.dies_opening = dies_opening
        self.erf: float | None = None
        self.spread = 0.1
        self.sizes: dict[tuple[str, int], float] = {}
        self.compensators: list[str] = []
        self.values["(EFL)"] = 50.0
        self.outputs["LIS"] = _lis()
        self.stop = 2
        self.log: Path | None = None
        self.file: Path | None = None
        self.searching = False
        self.searched: list[str] = []
        self.stop_requests = 0
        self.tor_error: str | None = None
        self.defaults = dict(SIZES)

    # -- the lens and its tolerances ------------------------------------------------

    def Command(self, text: str) -> str:  # noqa: N802
        up = text.strip().upper()
        self._release_held()
        if up.startswith("AUT;"):
            self.commands.append(text)
            for word in re.findall(r";\s*(BFL|XYZ)\b", up):
                self._events.OnCodeVError(f"Error: Invalid constraint {word}")
            return DONE
        if m := re.fullmatch(r'OUT (?:"(.+)"|T)', text, re.IGNORECASE):
            self.commands.append(text)
            self.log = Path(m.group(1)) if m.group(1) else None
            return DONE
        if up.startswith("SAV "):
            self.file = Path(text[4:].strip().strip('"'))
        if up.startswith("RES "):
            path = Path(text[4:].strip().strip('"'))
            if path.name == self.dies_opening:
                self.EvaluateExpression = self.Command = self._gone
                self._gone()
            if path.read_bytes()[:6] == b"broken":
                self._events.OnCodeVError(f"Error: Unable to open requested file {path}")
                return DONE
            super().Command(text)
            return DONE + ("" if self.erf is None else f"    Error function:  {self.erf:.7E}\r\n")
        if up.startswith(("DEL TOL", "DEL CMP", "DEF TOL", "CMP ", "TLI")) or re.fullmatch(r"D\w\w S1 [\d.]+", up):
            self.commands.append(text)
            return self._tolerances(up)
        return super().Command(text)

    def _gone(self, *args: Any) -> Any:
        raise OSError(GONE)

    def _tolerances(self, up: str) -> str:
        if up.startswith("DEL TOL"):
            self.sizes = {}
        elif up.startswith("DEL CMP"):
            self.compensators = []
        elif up.startswith("DEF TOL"):
            self.sizes = {(kind, 1): size for kind, size in self.defaults.items()}
        elif up.startswith("CMP "):
            self.compensators = [" ".join(up.split()[1:3])]
        elif up.startswith("TLI"):
            rows = [f"   {i} {kind} S{s}                        {size:.7f} v" for i, ((kind, s), size) in enumerate(self.sizes.items(), 1)]
            comp = [f"   1 {c}                        0.5000000 v" for c in self.compensators]
            return "\n".join(["                  TOLERANCES", *rows, "                  COMPENSATORS", *comp, ""])
        else:
            kind, _, size = up.split()
            self.sizes[(kind, 1)] = float(size)
        return DONE

    def EvaluateExpression(self, expression: str) -> Any:  # noqa: N802
        counts = {"(NUM TOL)": self.sizes, "(NUM CMP)": self.compensators}
        if expression.strip().upper() in counts:
            self._release_held()
            return float(len(counts[expression.strip().upper()]))
        return super().EvaluateExpression(expression)

    # -- long commands ----------------------------------------------------------------

    def AsyncCommand(self, text: str) -> None:  # noqa: N802
        if text.startswith("TOR"):
            self.commands.append(text)
            if self.tor_error:
                self._events.OnCodeVError(self.tor_error)
            self._async_output = self._tor()
            return
        if "GS Yes" not in text:
            return super().AsyncCommand(text)
        self.searched.append(text)
        if self.unlicensed:
            self._events.OnLicenseError("Feature is not in the license file")
            return
        self.searching = True
        self._write_solution("0", {"erf": 207.0})
        rows = []
        for i, found in enumerate(self.finds, 1):
            self._write_solution(str(i), found)
            rows.append(f"      {i}          {found['erf']:14.8f}          2 / 7              0.{i:02d}")
        self.log.write_text("\n".join([" CYCLE NUMBER 0:", " ERR. F.  =      207.00000000", "",
                                       " SOLUTION #         VALUE               CYCLES          CPU MINUTES",
                                       " ----------   ------------------   ------------------   -----------", *rows, ""]))
        self._executing_until = time.monotonic() + self.seconds

    def _write_solution(self, number: str, found: dict) -> None:
        lens = self._lens()
        lens["erf"] = found["erf"]
        if "radius" in found:
            lens["surfaces"][1]["rdy"] = found["radius"]
            lens["values"]["(EFL)"] = found["efl"]
            lens["spread"], lens["rms"] = found["spread"], {(1, f): found["rms"] for f in (1, 2, 3)}
        path = self.file.with_name(f"{self.file.stem}{number}.len")
        path.write_bytes(b"broken" if found.get("broken") else pickle.dumps(lens))
        if found.get("broken") == "last":
            path.with_name(f"{self.file.stem}{number}.1.len").write_bytes(pickle.dumps(lens))

    def _tor(self) -> str:
        grow = self.spread * self.sizes.get(("DLT", 1), 0.0) / SIZES["DLT"]
        rows = ["   DLT S1         0.0250000v      0.0100   -0.0090          0.075299  0.001000"]
        blocks, summary = [], ["      P E R F O R M A N C E   S U M M A R Y"]
        for f in (1, 2, 3):
            nominal = self.rms.get((1, f), 0.1)
            blocks.append(_block(1, f / 3, nominal, rows, grow, "0.374053  0.010000", [("97.7", grow)], grow))
            summary.append(f"             0.00, {f / 3:.2f}      1.00    {nominal:.4f}  {nominal + grow:.4f}    0.374053  0.010000")
        return "".join(blocks) + "\r\n".join(summary) + "\r\n"

    @property
    def IsExecutingCommand(self) -> bool:  # noqa: N802
        if self.searching and self.dies:
            raise OSError(GONE)
        if self.searching and time.monotonic() >= self._executing_until:
            self.searching = False
            with self.log.open("a") as fh:
                fh.write("                                         TIME LIMIT PASSED\n\n"
                         "    Normal AUTO Completion - GLOBAL_SYN is finished\n")
        return self.searching

    def StopCommand(self) -> None:  # noqa: N802
        self.stop_requests += 1
        self.killed.wait(30)


class SearchFactory:
    """Builds a SearchCodeV per session. The first is the user's; ``starts_fail`` lets that many later ones fail to start."""

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.instances: list[SearchCodeV] = []
        self.starts_fail = 0

    def __call__(self, handler_cls: type) -> SearchCodeV:
        fake = SearchCodeV(handler_cls, **self.kwargs)
        if self.instances and self.starts_fail:
            self.starts_fail -= 1
            fake._licence_error = True
        self.instances.append(fake)
        return fake

    @property
    def last(self) -> SearchCodeV:
        return self.instances[-1]
