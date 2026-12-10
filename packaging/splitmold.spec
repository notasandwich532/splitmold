# PyInstaller build: a self-contained SplitMold folder (no Python or venv needed).
#
#     python -m PyInstaller packaging/splitmold.spec --noconfirm
#
# Output: dist/SplitMold/ with
#   SplitMold.exe       the app (no console window)
#   splitmold-cli.exe   console twin: the command line (`splitmold-cli run ...`) and the
#                       pipeline's worker processes (`splitmold-cli -m splitmold.core.x`)
# Both share _internal/. A folder build, not one-file: a one-file exe unpacks itself on
# every start, and the pipeline starts a worker per tile.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
ICON = str(ROOT / "splitmold" / "ui" / "assets" / "icon.ico")

hidden = (
    collect_submodules("splitmold")      # workers and preloads are imported by name
    + collect_submodules("glcontext")    # moderngl picks its GL backend at run time
)
datas = (
    collect_data_files("splitmold", includes=["**/*.toml", "ui/assets/*"])
    + collect_data_files("trimesh")      # trimesh/resources (templates, schemas)
)

a = Analysis(
    [str(ROOT / "splitmold" / "__main__.py")],
    pathex=[str(ROOT)],
    hiddenimports=hidden,
    datas=datas,
    excludes=["matplotlib", "IPython", "jupyter", "notebook", "pytest", "PyQt5",
              "PySide6", "pandas"],
    noarchive=False,
)
if sys.platform == "win32":
    # Ship the newest Microsoft C++ runtime: packages bring their own copies, and an old
    # MSVCP140.dll (14.31, from one of them) makes open3d's DLL fail to initialise.
    # The build machine's System32 has the current redistributable (app-local copies of
    # these DLLs are allowed by its licence).
    import os
    sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    vc = ["msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "vcruntime140.dll",
          "vcruntime140_1.dll", "concrt140.dll", "vcomp140.dll"]
    a.binaries = [b for b in a.binaries if b[0].lower() not in vc]
    a.binaries += [(n, str(sys32 / n), "BINARY") for n in vc if (sys32 / n).exists()]

pyz = PYZ(a.pure)

gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name="SplitMold",
          icon=ICON, console=False, upx=False)
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="splitmold-cli",
          icon=ICON, console=True, upx=False)

coll = COLLECT(gui, cli, a.binaries, a.datas, name="SplitMold", upx=False)

# Licences, next to the executables: SplitMold's own, the notices, and every bundled
# package's licence texts in licenses/<package>/ (from its .dist-info).
import importlib.metadata as md
import re
import shutil

OUT = Path(DISTPATH) / "SplitMold"
LIC = OUT / "licenses"
shutil.rmtree(LIC, ignore_errors=True)
for f in ("LICENSE", "THIRD_PARTY_NOTICES.md", "README.md"):
    shutil.copy2(ROOT / f, OUT / f)
# build and test tools in the venv, not in the download
SKIP = {"pip", "setuptools", "wheel", "pyinstaller", "pyinstaller-hooks-contrib", "altgraph",
        "pefile", "pywin32-ctypes", "pytest", "iniconfig", "pluggy", "pygments", "colorama"}
# top-level modules and folders that made it into the build
bundled = {n.split(".")[0] for n, *_ in a.pure}
bundled |= {Path(dest).parts[0].split(".")[0] for dest, *_ in a.binaries + a.datas}
bundled = {b.lower() for b in bundled}


def _tops(dist):
    """The top-level import names a distribution installs."""
    out = set()
    for f in dist.files or []:
        p = f.parts[0]
        if p.endswith((".dist-info", ".data")) or p == "..":
            continue
        out.add(p.split(".")[0].lower())
    return out


for dist in md.distributions():
    name = (dist.metadata["Name"] or "").lower()
    if not name or name in SKIP or not (_tops(dist) & bundled):
        continue
    for f in dist.files or []:
        parts = f.parts
        info = next((i for i, p in enumerate(parts) if p.endswith(".dist-info")), None)
        if info is None or not re.search(r"(?i)licen[cs]e|copying|notice", "/".join(parts[info + 1:])):
            continue
        dst = LIC / name / Path(*parts[info + 1:])
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f.locate(), dst)
py_lic = Path(sys.base_prefix) / "LICENSE.txt"
if py_lic.exists():
    (LIC / "python").mkdir(parents=True, exist_ok=True)
    shutil.copy2(py_lic, LIC / "python" / "LICENSE.txt")
