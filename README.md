<p align="center">
  <img src="splitmold/ui/assets/icon.svg" alt="SplitMold icon" width="112">
</p>

<h1 align="center">SplitMold</h1>

<p align="center">
  Turn organic 3D meshes into drafted casting patterns: one-piece, or split in two at any angle with locating pins.
</p>

<p align="center">
  <a href="https://github.com/notasandwich532/splitmold/releases/latest"><b>Download for Windows</b></a>
  &nbsp;·&nbsp;
  <a href="docs/features.md"><b>Documentation</b></a>
  &nbsp;·&nbsp;
  <a href="docs/command-line.md"><b>Command line</b></a>
</p>

| Before | After |
|---|---|
| ![A frog sculpt loaded in SplitMold, with the overhang heatmap showing its undercuts in red and its too-steep walls in yellow](docs/before.png) | ![The same frog as a split pattern: two drafted halves, cut along an angled parting plane](docs/after.png) |

SplitMold turns a sculpt, a scan or any other organic mesh into a pattern that pulls cleanly out of the sand. It fills the undercuts, tapers every wall to a draft angle you choose, and rebuilds a smooth, watertight surface ready to 3D print. Patterns can be one-piece, flat on the plate, or split along a parting plane at any angle into two halves with matching holes for locating pins. It's made for sand casting, but the same patterns suit other processes that need draft, such as vacuum forming or silicone molds. Dark mode by default.

## Getting it
Download the zip from the [latest release](https://github.com/notasandwich532/splitmold/releases/latest), unzip it anywhere and double-click `SplitMold.exe`. Nothing needs installing (64-bit Windows 10 or 11). The app isn't code-signed, so the first time Windows may say "Windows protected your PC": click **More info**, then **Run anyway**.

The pipeline is heavy on memory and CPU. It was tested on a 6-core laptop (i7-10750H) with 32 GB of RAM; at fine resolutions each parallel worker can use a few GB, so on a smaller machine lower *Parallel workers* in the settings. Any graphics card with OpenGL 3.3 will do.

## Features

Every panel and setting, with what it does, is described in [docs/features.md](docs/features.md).

### Patterns
- **Draft and undercut fill:** every wall is tapered to the draft angle, and anything that would trap the sand (an undercut) is filled in, so the pattern pulls straight out.
- **One-piece patterns,** flat on the plate, cut at the part's base or standing on a drafted plinth.
- **Split patterns:** cut along a parting plane at any angle. Each half is drafted away from the plane and lies with its parting face on the plate, ready to print.
- **Locating pins:** blind holes in both halves at matching positions, for dowel pins. They're auto-placed on the parting face, or placed by hand, and can be dragged around at any time, with warnings when one is too close to the edge or would break through a thin half.
- **Screw holes:** pilot holes to drive a screw into and lift the pattern out of the sand, in the base of a one-piece pattern or the parting face of each split half. Sized separately from the pins (3 mm by default), auto-placed near the centre of mass where the pattern is thick enough, or placed and dragged by hand like the pins.
- **Irregular parting line:** keep chosen underside recesses open on a one-piece pattern, so the sand forms green-sand cores there instead of the pattern filling them. Their walls get reverse draft, at their own angle.
- **Holes to divots:** click a round hole too small to cast and it's filled in, with a rounded divot at each open end to centre a drill in the casting.
- **Matching parting outlines** (optional): a low drafted flange closes the thin sliver where one half's parting face falls short of the other's.

### Preparing a part
- **Overhang heatmap:** red shows the undercuts that will be filled, yellow the walls steeper than the draft angle. It updates as you turn the part.
- **Orientation:** set the pull direction with the ±X/±Y/±Z buttons, by clicking a face to pull along, or by clicking a face to lay on the plate.
- **Parting plane:** slide it along the pull direction, jump to the largest cross-section, or let **Find best parting planes** try every direction and height and rank them by how little material the drafted halves add.
- **Units and scale:** pick the units the mesh was exported in, scale by percent (shrinkage allowance included), or type the size you want along any axis.
- **Volume and weight:** the status bar shows the part's or pattern's volume, and what it would weigh cast in aluminium and in copper.

### Generating
- **Preview:** a quick, coarse run to check the setup, saved separately so it never overwrites the final pattern.
- **Detail preview:** run the final resolution over just a few tiles you drag out on the grid, to see how fine features will turn out before committing to a long run.
- **Parallel:** the part is cut into tiles that are processed on every CPU core, then welded back together. From the command line, an interrupted run can resume from the tiles already done.
- **Input / Result toggle** to compare the generated pattern with the original mesh.

### Files and settings
- **Projects** (`.splitmold`) keep the mesh path, orientation, parting plane, recesses, pins and any changed settings. Outputs go next to the project.
- **Every setting is editable** in the Settings tab, with a tooltip and a reset for each one. Settings that do nothing in the current setup are hidden. Save your own defaults for new parts.
- **Opens** STL, OBJ, PLY and 3MF; **writes** STL (`_top` and `_bottom` for split patterns).
- **Command line:** `splitmold-cli run` runs the whole pipeline without the window, for batch jobs. See [docs/command-line.md](docs/command-line.md).

## Building from source
SplitMold is Python (3.12 or 3.13): the pipeline uses NumPy, SciPy, scikit-image, trimesh, manifold3d and Open3D, and the app is Dear PyGui with a moderngl viewport.

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt      # Linux: .venv/bin/pip
.venv\Scripts\python -m splitmold                  # the app; or: -m splitmold part.stl
.venv\Scripts\python -m pytest                     # tests
```

The Windows download is built with PyInstaller: `pip install pyinstaller`, then `python -m PyInstaller packaging/splitmold.spec --noconfirm` makes `dist/SplitMold/`. Pushing a `v*` tag builds it on GitHub Actions and attaches it to a release.

It's made for Windows. The pipeline and the app are written to run on Linux too (OpenGL 3.3 for the viewport, and `python3-tk` for the file dialogs), but they aren't tested there, so they may need small fixes.

## Credits
SplitMold was developed with [Claude](https://www.anthropic.com/claude), Anthropic's AI model, working in [Claude Code](https://www.anthropic.com/claude-code). The design, the decisions and the testing in use are the author's; Claude wrote all of the code, to that direction.

## Licence
SplitMold is free software under the [GNU General Public License v3.0 or later](LICENSE). It's built on Open3D, manifold3d, trimesh, Dear PyGui, Python and other libraries: see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The Windows zip includes all of their licence texts.
