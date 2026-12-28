"""A stand-in for CODE V's catalog macro and what the real one does without asking (measured on 2025.03):

- it overwrites as many surfaces as the part has, from the one it is given, and inserts only those that do not fit before the image
- the last surface of the part keeps the thickness that was there
- it deletes the paraxial image solve, with a warning
- a part it does not know is an error, and a catalog it does not know only a printed text

The catalog here is made up.
"""

from __future__ import annotations

import re

from fake_zoom import DONE, ZoomCodeV

CATALOG = """! Edmund Optics catalog: 01/2020 data
! made up for the tests

1001
! Made-up achromat 1001
! TYPE = ACH      ; EFL =    40.000 ; DIA =    20.000 ; GLA = NBK7/HF1
rdm y ; dim mm
S     25.000     6.000  NBK7               ; cir    9.500 ; cir edg    10.000
    SPH
    SLB "Made-up 1001"
S    -18.000      2.000  HF1                ; cir    9.500 ;
    SPH
S  ; RDY  -60.000 ; GLA        ; cir    9.500 ; cir edg    10.000
    SPH

1002
! Made-up plano-convex 1002
! TYPE = PCX      ; EFL =   100.000 ; DIA =    25.000 ; GLA = NBK7
rdm y ; dim mm
S     51.680     4.000  NBK7               ; cir    12.000 ; cir edg    12.500
    SPH
S  ; RDY  0.0 ; GLA        ; cir    12.000 ; cir edg    12.500
    SPH

1003
! Made-up double concave 1003
! TYPE = DCV      ; EFL =   -100.000 ; DIA =    25.000 ; GLA = NBK7
rdm y ; dim mm
S     -104.0     3.000  NBK7               ; cir    12.000 ; cir edg    12.500
S  ; RDY  104.0 ; GLA        ; cir    12.000 ; cir edg    12.500
"""
THORLABS = """! Thorlabs Corporation catalog: 1/19 data

TX100-A
! Made-up plano-convex, coated
! TYPE = PCX ; EFL = 102.000 ; DIA = 25.400 ; GLA = NBK7
rdm y; dim mm
S ; RDY 52.700; THI 3.600; GLA NBK7; SPH
  SLB 'Made-up TX100-A'
  CIR 11.430; CIR EDG 12.700
S ; RDY 0.0; GLA ; SPH
  CIR 11.430; CIR EDG 12.700

1002
! The same number as another vendor's
! TYPE = PCX ; EFL = 30.000 ; DIA = 10.000 ; GLA = NBK7
rdm y; dim mm
S ; RDY 15.500; THI 3.000; GLA NBK7; ASP
  K -1.0; A 1.0e-6; B 0.0
  CIR 4.500; CIR EDG 5.000
S ; RDY 0.0; GLA ; SPH
  CIR 4.500; CIR EDG 5.000
"""


class CatalogCodeV(ZoomCodeV):
    def __init__(self, handler_cls: type, **kwargs) -> None:
        super().__init__(handler_cls, **kwargs)
        self.drops_edges = False  # True: the macro forgets the edge apertures
        self.unit = "M"

    def EvaluateExpression(self, expression: str):  # noqa: N802
        return self.unit if expression.strip().upper() == "(DIM)" else super().EvaluateExpression(expression)

    def Command(self, text: str) -> str:  # noqa: N802
        up = text.strip().upper()
        if m := re.fullmatch(r"INS S(\d+)", up):
            k = int(m[1])
            self.surfaces.insert(k, {"rdy": 1e18, "thi": 0.0, "gla": "", "cir": None})
            self.stop += self.stop >= k
        elif m := re.fullmatch(r"IN CV_MACRO:CATALOG '(\w\w)' '(\S+)' (\d+)", up):
            self._enter_part(m[1], m[2], int(m[3]))
        elif m := re.fullmatch(r"FLY S(\d+)\.\.(\d+)", up):
            self._flip(int(m[1]), int(m[2]))
        elif up in ("PIM", "PIM YES"):
            self.image_solve = True
        else:
            return super().Command(text)
        self.commands.append(text)
        self._focus()
        return DONE

    def _enter_part(self, vendor: str, part: str, at: int) -> None:
        parts = {("EO", "1001"): [(25.0, 6.0, "NBK7", 9.5, 10.0), (-18.0, 2.0, "HF1", 9.5, None), (-60.0, 0.0, "", 9.5, 10.0)],
                 ("EO", "1002"): [(51.68, 4.0, "NBK7", 12.0, 12.5), (1e18, 0.0, "", 12.0, 12.5)],
                 ("TL", "1002"): [(15.5, 3.0, "NBK7", 4.5, 5.0), (1e18, 0.0, "", 4.5, 5.0)]}
        if (vendor, part) not in parts:
            self._events.OnCodeVError(f"Error: Lens {part} not found in the catalog.")
            return
        size = {"M": 1.0, "I": 25.4}[self.unit]
        over = min(at + len(parts[(vendor, part)]), len(self.surfaces) - 1)
        gap = self.surfaces[over - 1]["thi"]
        new = [{"rdy": r if abs(r) > 1e10 else r / size, "thi": t / size, "gla": g, "cat": "SCHOTT" if g == "NBK7" else "CDGM" if g else "",
                "cir": c / size, "edg": None if e is None or self.drops_edges else e / size} for r, t, g, c, e in parts[(vendor, part)]]
        if (vendor, part) == ("TL", "1002"):
            new[0].update({"typ sur": "ASP", "shape": {("K", 0): -1.0, ("A", 0): 1e-6}})
        new[-1]["thi"] = gap
        self.surfaces[at:over] = new
        if self.image_solve:
            self.image_solve = False
            self.zoomed.pop("PIM", None)
            self._events.OnCodeVWarning("Warning:  PIM solve deleted.")

    def _flip(self, a: int, b: int) -> None:
        old = self.surfaces[a:b + 1]
        gap = old[-1]["thi"]
        turned = []
        for k, s in enumerate(reversed(old)):
            medium = old[len(old) - 2 - k] if k < len(old) - 1 else {"thi": gap, "gla": "", "cat": ""}
            turned.append({**s, "rdy": s["rdy"] if abs(s["rdy"]) > 1e10 else -s["rdy"], **{key: medium[key] for key in ("thi", "gla", "cat")},
                           "shape": {key: v if key[0] == "K" else -v for key, v in s.get("shape", {}).items()}})
        self.surfaces[a:b + 1] = turned
