"""Launch the server over stdio as an MCP client would, and call its tools.

    .venv\\Scripts\\python.exe scripts\\mcp_client_test.py
"""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def payload(result) -> dict:
    if getattr(result, "structured_content", None):
        return result.structured_content
    if getattr(result, "structuredContent", None):
        return result.structuredContent
    return json.loads(result.content[0].text)


async def main(work: str) -> int:
    # Pass the full environment: the SDK's default is a trimmed one, which drops
    # the licence-server variable CODE V needs. The manual and glass tools are
    # off by default; this script is not an AI client, so it turns them on.
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "codev_mcp"],
        env={**os.environ, "CODEV_REFERENCE_TOOLS": "true", "CODEV_START_DIR": work},  # not the user's snapshots and searches
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print("tools:", ", ".join(t.name for t in tools.tools))

            async def call(tool: str, **args):
                out = payload(await session.call_tool(tool, args))
                print(f"--- {tool} {args or ''}")
                print(json.dumps(out, indent=1, default=str)[:2500])
                return out

            ok = True
            st = await call("session_status")
            ok &= st["running"] is False  # engine must not start with the server

            # Reference tools work without CODE V and must not start it.
            ok &= (await call("reference_status"))["built"]
            ok &= len((await call("search_manual", query="glass expert", limit=3))["results"]) > 0
            ok &= (await call("lookup_glass", name="NBK7_SCHOTT"))["matches"][0]["name"] == "NBK7"
            ok &= (await call("search_glass", nd=1.62, vd=36.4, limit=3))["ok"]
            # Every vendor catalog answers without CODE V; print only whether it did (the data is the vendors').
            found = payload(await session.call_tool("find_catalog_lens", {"part": "49353", "vendor": "Edmund"}))
            print("--- find_catalog_lens", found["ok"])
            ok &= found["ok"] and found["parts"][0]["efl"] == 35.0
            ok &= (await call("session_status"))["running"] is False
            ok &= (await call("open_lens", path="cv_lens:cooke1"))["ok"]
            ok &= (await call("get_system_summary"))["ok"]
            table = await call("get_surface_table")
            ok &= table["ok"]

            # Typed analyses on the unmodified Cooke triplet.
            spot = await call("get_rms_spot")
            ok &= spot["ok"] and len(spot["results"]) == 3
            # Manual's worked example: RMSSPOT(1,1,1,.01) on cooke1 = 0.008562
            ok &= abs(spot["results"][0]["rms_spot_diameter"] - 0.00856) < 2e-4
            wfe = await call("get_wavefront_error")
            ok &= wfe["ok"] and all(0 < r["strehl_psf"] <= 1 for r in wfe["results"])
            # Marechal is withheld where it fails (fields 2 and 3 are ~0.7-0.8 waves).
            ok &= wfe["results"][0]["strehl_marechal"] is not None
            ok &= all(r["strehl_marechal"] is None for r in wfe["results"][1:])
            ok &= abs(wfe["results"][0]["strehl_psf"] - wfe["results"][0]["strehl_marechal"]) < 0.05
            # The PSFs of fields 2 and 3 slightly overfill the grid, and CODE V says so.
            ok &= [r["strehl_psf_reliable"] for r in wfe["results"]] == [True, False, False]
            ok &= "not the reference wavelength" in wfe["note"]
            best = await call("get_wavefront_error", best_focus=True, fields=[1])
            ok &= best["ok"] and best["results"][0]["rms_waves"] <= wfe["results"][0]["rms_waves"]
            fa = await call("get_field_aberrations")
            ok &= fa["ok"] and len(fa["rows"]) == 11 and abs(fa["max_distortion"]["percent"] - 1.24963) < 1e-4
            m = await call("get_mtf", frequencies=[20, 40], fields=[1, 3])
            ok &= m["ok"] and len(m["results"]) == 4
            ok &= all(
                0 <= r[a]["modulation"] <= r[a]["diffraction_limit"] + 1e-6 <= 1 + 1e-6
                for r in m["results"]
                for a in ("azimuth_0", "azimuth_90")
            )
            # On axis the two azimuths must agree for a rotationally symmetric lens.
            ok &= abs(m["results"][0]["azimuth_0"]["modulation"] - m["results"][0]["azimuth_90"]["modulation"]) < 1e-6
            # Bad inputs must fail, not return numbers.
            ok &= (await call("get_rms_spot", fields=[9]))["ok"] is False
            ok &= (await call("get_mtf", frequencies=[], fields=[1]))["ok"] is False

            # Requirements through the protocol. The title keeps them off any lens in the real data folder.
            ok &= (await call("run_command", command="tit 'codev-mcp client test'"))["ok"]
            rq = await call("set_requirements", requirements=[
                {"quantity": "efl", "target": 50, "tolerance": 0.5}, {"quantity": "distortion", "max": 1}])
            ok &= rq["ok"] and len(rq["requirements"]) == 2
            cr = await call("check_requirements")
            ok &= cr["verdict"] == "fail" and [x["status"] for x in cr["requirements"]] == ["pass", "fail"]
            ok &= (await call("compare_versions", snapshots=[]))["ok"] is False  # only one version
            rq = await call("set_requirements", remove=["efl", "distortion"])
            ok &= rq["ok"] and rq["requirements"] == []

            # Manufacturability and a glass swap there and back.
            mf = await call("check_manufacturability", min_edge=1.0)
            ok &= mf["ok"] and mf["verdict"] == "fail" and [e["surfaces"] for e in mf["elements"]] == [[1, 2], [3, 4], [5, 6]]
            rg = await call("replace_glass", old="SK16_SCHOTT", new="NSK16_SCHOTT")
            ok &= rg["ok"] and [x["surface"] for x in rg["replaced"]] == [1, 5]
            ok &= (await call("replace_glass", surfaces=[1, 5], new="SK16_SCHOTT"))["ok"]

            # Edit tools through the protocol, including the typed changes list.
            ed = await call("set_surface", surface=2, thickness=5.4)
            ok &= ed["ok"] and ed["after"]["thickness"] == 5.4
            ok &= (await call("set_surface", surface=6, thickness=30))["ok"] is False  # PIM solve
            sv = await call("set_variables", changes=[
                {"surface": 1, "parameter": "radius", "vary": True},
                {"surface": 2, "parameter": "thickness", "vary": True},
            ])
            ok &= sv["ok"] and all(x["now"] == "variable" for x in sv["results"])
            lv = await call("list_variables")
            ok &= {"surface": 1, "parameter": "radius"} in lv["variables"]

            # An asphere and a tilt there and back, and what a sphere cannot vary.
            sa = await call("set_asphere", surface=1, conic=-0.5, coefficients={"r^4": 1.25e-7})
            ok &= sa["ok"] and sa["after"]["coefficients"] == {"r^4": 1.25e-7}
            sv = await call("set_variables", changes=[{"surface": 1, "parameter": "r^4", "vary": True}])
            ok &= sv["ok"] and sv["results"][0]["now"] == "variable"
            ok &= (await call("set_variables", changes=[{"surface": 2, "parameter": "conic", "vary": True}]))["ok"] is False
            ok &= (await call("set_asphere", surface=1, shape="sphere"))["ok"] is False
            ok &= (await call("set_asphere", surface=1, shape="sphere", discard=True))["ok"]
            sd = await call("set_decenter", surface=3, kind="decenter_and_return", tilt_alpha=0.1)
            ok &= sd["ok"] and sd["after"]["tilt_alpha"] == 0.1
            table = (await call("get_surface_table"))["surfaces"]
            ok &= [r["surface"] for r in table if "shape" in r or "decenter" in r] == [3]
            ok &= (await call("set_decenter", surface=3, kind="none"))["ok"]

            # A zoom there and back, and an edit that would have overwritten it.
            zo = await call("set_zoom", positions=2, titles=["wide", "tele"],
                            changes=[{"parameter": "thickness", "surface": 2, "values": [5.4, 6]},
                                     {"parameter": "paraxial_image_solve", "value": True}])
            ok &= zo["ok"] and zo["first_order"]["after"][0]["efl"] != zo["first_order"]["after"][1]["efl"]
            zoom = (await call("get_system_data"))["zoom"]
            ok &= zoom["titles"] == ["wide", "tele"] and {"parameter": "thickness", "surface": 2, "values": [5.4, 6.0]} in zoom["values"]
            ok &= (await call("set_surface", surface=2, thickness=5.5))["ok"] is False
            zo = await call("set_zoom", positions=1)
            ok &= zo["ok"] and zo["zoom"] is None and zo["lost"]["positions"][0]["title"] == "tele"
            ok &= "zoom" not in await call("get_system_data")

            ok &= (await call("run_command", command="thi s2 5.5"))["ok"]
            ok &= (await call("evaluate", expression="(THI S2)")).get("value") == 5.5
            # A bad database item must come back as a failure, not a stale value.
            bad = await call("evaluate", expression="(NOTANITEM)")
            ok &= bad["ok"] is False and "value" not in bad
            pre = (await call("evaluate", expression="(THI S2)"))["value"]
            long = await call("start_long_command", command="aut; mxc 5; go")
            ok &= long["ok"] and long.get("snapshot", "").startswith("auto-")
            for _ in range(30):
                poll = await call("poll_long_command", wait_s=2)
                if not poll.get("executing"):
                    break
            ok &= poll["ok"] and not poll.get("executing")
            # Plots come back as image content after a JSON summary.
            pl = await session.call_tool("plot", {"kind": "layout", "max_pixels": 800})
            kinds = [c.type for c in pl.content]
            print("--- plot layout:", kinds)
            ok &= kinds[0] == "text" and json.loads(pl.content[0].text)["ok"] and "image" in kinds[1:]
            bad = await session.call_tool("plot", {"kind": "spot", "settings": "NOTACOMMAND"})
            ok &= [c.type for c in bad.content] == ["text"] and not json.loads(bad.content[0].text)["ok"]

            # A short global search beside the session, and the ranking of what it found.
            gs = await call("global_search", minutes=0.2, constraints=[{"quantity": "EFL", "equals": 50}],
                            thickness_limits={"min_edge": 1, "min_center": 1}, keep=2)
            ok &= gs["ok"] and gs["state"] == "searching"
            for _ in range(15):
                gs = await call("get_global_search_result", wait_s=20)
                if not gs.get("executing"):
                    break
            ok &= gs["ok"] and gs["solutions"][0]["label"] == "search-1-01" and len(gs["solutions"]) <= 2
            rank = {"snapshots": ["search-1-*"], "include_current": True, "tolerance_sizes": {"DLT": 0.02},
                    "measures": [{"quantity": "rms_spot_diameter"}]}
            rv = await call("rank_versions", **rank)
            while rv.get("executing"):
                rv = await call("rank_versions", **rank)
            ok &= rv["ok"] and len(rv["versions"]) == len(gs["solutions"]) + 1 and rv["tolerances"]["sizes"]["DLT"] == 0.02
            ok &= (await call("delete_snapshot", label="search-1-*"))["search_files_deleted"]

            # The automatic snapshot undoes the optimization, verified.
            ok &= (await call("evaluate", expression="(THI S2)"))["value"] != pre  # AUT moved it
            undo = await call("restore_snapshot", label=long["snapshot"])
            ok &= undo["ok"] and (await call("evaluate", expression="(THI S2)"))["value"] == pre
            ok &= any(x["label"] == long["snapshot"] for x in (await call("list_snapshots"))["snapshots"])
            ok &= (await call("delete_snapshot", label=long["snapshot"]))["ok"]
            # The radii on made-up test plates, 1% apart; then an achromat behind the lens.
            with tempfile.TemporaryDirectory() as folder:
                plates = Path(folder) / "plates.txt"
                plates.write_text("\n".join(f"{5 * 1.01 ** k:.3f} T{k}" for k in range(700)))
                fit = await call("fit_test_plates", plates=str(plates), constraints=[{"quantity": "EFL", "equals": 50}])
                report = await call("write_handoff_report", path=str(Path(folder) / "lens.html"), note="A test")
                ok &= report["ok"] and Path(report["report"]).stat().st_size > 50_000 and Path(report["prescription"]).is_file()
                ok &= (await call("write_handoff_report", path=str(Path(folder) / "lens.html")))["ok"] is False  # it is there
                ok &= (await call("delete_snapshot", label=report["lens_version"]["snapshot"]))["ok"]
            ok &= fit["ok"] and len(fit["fitted"]) == 6 and all(f["plate"] for f in fit["fitted"])
            put = await call("insert_catalog_lens", part="49353", at=7, vendor="Edmund", reversed=True, space_before=30)
            ok &= put["ok"] and put["orientation"]["reversed"] is True

            ok &= (await call("stop_session"))["ok"]
            print("MCP CLIENT TEST", "PASSED" if ok else "FAILED")
            return 0 if ok else 1


if __name__ == "__main__":
    folder = tempfile.mkdtemp(prefix="codev-client-")
    try:
        code = asyncio.run(main(folder))
    finally:
        for _ in range(20):  # CODE V keeps its starting directory open briefly after stopping
            shutil.rmtree(folder, ignore_errors=True)
            if not os.path.exists(folder):
                break
            time.sleep(0.5)
    raise SystemExit(code)
