"""Headless entry point.

    python -m splitmold run [settings.toml] [--input IN] [--output OUT] [--resume]
    python -m splitmold defaults            # print the default settings
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import Settings


def _progress_printer():
    last = [""]

    def progress(stage: str, frac: float) -> None:
        msg = f"[{frac * 100:5.1f}%] {stage}"
        if msg != last[0]:
            last[0] = msg
            print(msg, flush=True)
    return progress


def cmd_run(a: argparse.Namespace) -> int:
    from .core.pipeline import Job, Pipeline, PipelineError
    from .core.procs import Cancelled

    s = Settings.load(a.settings, user=not a.no_user_defaults)
    if a.input:
        s["mesh.input_file"] = a.input
    if a.output:
        s["mesh.output_file"] = a.output
    if not s["mesh.input_file"]:
        print("ERROR: no input mesh (set mesh.input_file or pass --input)")
        return 2
    # Relative paths in a settings file are relative to that file.
    base = Path(a.settings).resolve().parent if a.settings else Path.cwd()
    inp = (base / s["mesh.input_file"]).resolve()
    out = (base / s["mesh.output_file"]).resolve()
    if a.split:
        s["split.enabled"] = True
    job = Job(s, inp, out, resume=a.resume)
    if a.scale is not None and a.scale <= 0:
        print("ERROR: --scale must be > 0")
        return 2
    if a.plane or a.scale:
        import numpy as np
        from .core.orient import plane_transform
        from .project import scale_matrix
        T = np.eye(4)
        if a.plane:
            v = [float(x) for x in a.plane.split(",")]
            if len(v) != 6:
                print("ERROR: --plane needs px,py,pz,nx,ny,nz")
                return 2
            T = plane_transform(v[:3], v[3:])
        job.extras["transform"] = T @ scale_matrix(a.scale or 1.0)
    if a.region:
        from .core.tiling import cells_for_box
        v = [float(x) for x in a.region.split(",")]
        if len(v) != 4:
            print("ERROR: --region needs x0,x1,y0,y1 (mm, parting/base plane frame)")
            return 2
        job.extras["region"] = cells_for_box(*v, s["tiling.tile_size"])
    if a.pins:
        job.extras["pins"] = [tuple(float(c) for c in p.split(","))
                              for p in a.pins.split(";") if p.strip()]
    if a.screws:
        s["screws.enabled"] = True
        if a.screws.strip().lower() != "auto":
            job.extras["screws"] = [tuple(float(c) for c in p.split(","))
                                    for p in a.screws.split(";") if p.strip()]
    if a.auto_recess:
        import numpy as np
        import trimesh
        from .core.recess import detect_recesses
        s["recess.enabled"] = True
        m = trimesh.load(inp, force="mesh")
        found = detect_recesses(m, np.eye(4), s["recess.flood_angle_deg"])
        print(f"Auto-detected {len(found)} recess(es)")
        job.extras["recess_faces"] = np.concatenate(found) if found else []
    pipe = Pipeline(job, log=lambda m: print(m, flush=True), progress=_progress_printer())
    try:
        pipe.run()
    except KeyboardInterrupt:
        pipe.cancel()
        return 130
    except Cancelled:
        return 130
    except PipelineError as e:
        print(f"ERROR: {e}")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in ("run", "defaults", "gui", "-h", "--help"):
        from .ui.app import main as gui_main       # splitmold [mesh.stl | project.splitmold]
        return gui_main(argv[:1])
    ap = argparse.ArgumentParser(prog="splitmold")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run", help="run the pipeline headless")
    r.add_argument("settings", nargs="?", default=None)
    r.add_argument("--input")
    r.add_argument("--output")
    r.add_argument("--resume", action="store_true", help="reuse existing work files")
    r.add_argument("--no-user-defaults", action="store_true")
    r.add_argument("--auto-recess", action="store_true",
                   help="irregular parting line: keep all auto-detected underside recesses")
    r.add_argument("--split", action="store_true", help="make a split pattern")
    r.add_argument("--plane", help="parting/base plane 'px,py,pz,nx,ny,nz' (normal = pull "
                                   "direction of the top half); default: mesh as-is, z=0")
    r.add_argument("--scale", type=float, help="resize the mesh by this factor first "
                                               "(e.g. 1000 for a mesh in metres, 1.5 = 150%%); "
                                               "--plane is in the resized frame")
    r.add_argument("--region", help="detail preview: only the tile cells covering "
                                    "'x0,x1,y0,y1' (mm, in the oriented frame)")
    r.add_argument("--pins", help="pin positions 'x,y;x,y;...' (split patterns)")
    r.add_argument("--screws", help="screw holes to lift the pattern out: positions "
                                    "'x,y;x,y;...', or 'auto' to place them")
    sub.add_parser("defaults", help="print default settings")
    g = sub.add_parser("gui", help="start the GUI (default)")
    g.add_argument("path", nargs="?", help="mesh or .splitmold project to open")
    a = ap.parse_args(argv)

    if a.cmd == "run":
        return cmd_run(a)
    if a.cmd == "defaults":
        print(Settings.defaults().to_toml())
        return 0
    from .ui.app import main as gui_main
    return gui_main([a.path] if a.path else [])


if __name__ == "__main__":
    sys.exit(main())
