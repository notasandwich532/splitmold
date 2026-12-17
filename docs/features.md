# SplitMold features

Every panel and feature in SplitMold: what it does, how it's used, and what its settings mean.
For running the pipeline without the window, see [command-line.md](command-line.md).

Every setting also has a tooltip in the app: hover over its name.

## Contents

- [The basics](#the-basics)
- [How a pattern is made](#how-a-pattern-is-made)
- [The window](#the-window)
- [Pattern: units, scale and resolution](#pattern-units-scale-and-resolution)
- [Overhang heatmap](#overhang-heatmap)
- [Orientation and the parting plane](#orientation-and-the-parting-plane)
- [Locating pins](#locating-pins)
- [Screw holes](#screw-holes)
- [Irregular parting line](#irregular-parting-line)
- [Holes to divots](#holes-to-divots)
- [Detail preview](#detail-preview)
- [Generating](#generating)
- [Settings](#settings)
- [Choosing a resolution](#choosing-a-resolution)
- [Files: projects, outputs and work files](#files-projects-outputs-and-work-files)
- [Controls at a glance](#controls-at-a-glance)

---

## The basics

A casting pattern has to come out of the sand without tearing the mold. That means two things:

- **No undercuts.** Nothing may overhang the direction the pattern is pulled out in, or it would
  drag sand with it. SplitMold fills every undercut in.
- **Draft.** Every wall must taper slightly, so the pattern loosens as soon as it starts to move.
  SplitMold tapers every wall to the **draft angle** you set (6° by default).

A pattern is either:

- **One-piece:** it sits flat on the plate and is pulled straight up. Good for parts with a flat
  or simple underside.
- **Split (2 halves):** the part is cut along a **parting plane** into a top and a bottom half.
  Each half is drafted away from the plane, so each pulls out of its own half of the flask (cope
  and drag). Good for rounded parts that would have big undercuts as one piece. The halves line up
  with **locating pins** in matching holes.

The **pull direction** is the way the pattern (or the top half) comes out of the sand. It's
always "up" in SplitMold: the part is turned so its pull direction is +Z.

---

## How a pattern is made

1. **Orient:** the part is turned so the pull direction points up and the parting plane (or the
   base) is at z = 0. A split part is cut there, and the bottom half is turned over so its
   parting face is its base too.
2. **Tile:** the part is cut into overlapping square tiles, which are processed in parallel.
3. **Voxelize, fill and draft:** each tile becomes a grid of small cubes (voxels). Working down
   from the top, every layer is made at least as large as the layer above it, which fills the
   undercuts, and grown outward by the draft angle.
4. **Surface:** the voxels are smoothed and turned back into a triangle mesh.
5. **Combine:** the tiles are welded back into one mesh.
6. **Rebuild:** a Poisson reconstruction and feature-preserving smoothing give a clean, watertight
   surface without the voxel stair-steps.
7. **Pins:** the locating holes are cut into both halves.

For a split pattern, steps 3 to 7 run once per half.

---

## The window

| Part | What it's for |
|---|---|
| **Left panel, Prepare tab** | Everything that's specific to this part: pattern type, size, orientation, parting plane, pins, screw holes, recesses, holes to divots. |
| **Left panel, Settings tab** | Every pipeline setting. See [Settings](#settings). |
| **Output and run buttons** | Where the pattern is saved, the progress bar, and **Preview**, **Generate pattern** and **Cancel**. |
| **Viewport** | The part, the parting plane, pins and the result. Preset views (Iso, Top, Front, Right), Fit, and Perspective/Orthographic along the top. |
| **Log** | What the pipeline is doing. Errors and warnings are counted in its title; **Copy all** puts the whole log on the clipboard. Drag its top edge to resize it. |
| **Status bar** | The mesh's name, face count, size and whether it's watertight; the volume and cast weight; the mouse controls, or what the active tool expects you to click. |

**Open mesh** (`Ctrl+O`) loads an STL, OBJ, PLY or 3MF. **Open project** and **Save** (`Ctrl+S`)
work with `.splitmold` projects. You can also drop a mesh or project onto `SplitMold.exe`, or
pass one on the command line.

**Pattern type** at the top of the Prepare tab switches between **One-piece** and **Split (2
halves)**. The panels below change to suit: pins are only for split patterns, and the irregular
parting line only for one-piece patterns.

### Volume and weight

The status bar shows the volume of the part (or, once a pattern is generated and the Result view
is showing, of the pattern, both halves together), and what it would weigh cast solid in
**aluminium** (2.70 g/cm³) and **copper** (8.96 g/cm³). If the mesh isn't watertight, the
figures are approximate: they're marked with `~` and shown in amber.

---

## Pattern: units, scale and resolution

| Setting | What it does |
|---|---|
| **Mesh units** | STL files have no units. Pick what the file was exported in (mm, cm, m or inch); the pattern is always made in mm. It's guessed when a mesh is opened, from its size. |
| **Scale (%)** | Resizes the part uniformly. 100% is as modelled. Add your metal's shrinkage allowance here: about 101.3% for aluminium, 102% for copper alloys. **R** goes back to 100%. |
| **Size X / Y / Z (mm)** | The part's size as oriented. Type a size for any one axis and press Enter to scale the whole part to it. |
| **Voxel size** | The resolution. Smaller keeps finer detail but is much slower: see [Choosing a resolution](#choosing-a-resolution). |
| **Draft angle** | The taper on the walls, in degrees. 1–3° is common for smooth patterns; organic parts and rough prints release better with more. |

Changing the scale moves the parting plane and pins with the part, and clears any generated
result (it no longer matches).

---

## Overhang heatmap

With **Overhang heatmap** ticked (View panel, or View menu), the part is coloured by how its
faces lie relative to the pull direction:

| Colour | Means |
|---|---|
| **Red** | Undercut: the face points down, away from the pull. It will be filled in. |
| **Yellow** | Wall steeper than the draft angle: it will be tapered out. |
| Grey | Fine as it is. |

For a split pattern each half is judged against its own pull direction, so the heatmap shows
what both halves will add. Turning the part or moving the parting plane updates it straight away:
it's the quickest way to find a good orientation.

---

## Orientation and the parting plane

### Pull direction

| Control | What it does |
|---|---|
| **±X, ±Y, ±Z** | Pull along an axis of the mesh as it was modelled. |
| **Pick face: pull along it** | Click a face: it will point straight up. |
| **Pick face: lay on plate** | Click a face: it will sit flat on the plate (it points straight down). Good for parts with a flat back. |

Esc cancels a pick.

### Parting plane (split patterns)

With **Split (2 halves)** chosen, the panel is called *Orientation & parting plane* and has more:

| Control | What it does |
|---|---|
| **Height slider** | Moves the parting plane along the pull direction. The text below gives the height of each half. |
| **Max section** | Moves the plane to the part's largest cross-section: usually the best height for a two-part mold. |
| **Match parting outlines** | See below. |
| **Find best parting planes** | Searches every pull direction and plane height, and lists the best few (see below). |

The parting plane is drawn in the viewport, with the part's outline where the plane cuts it.

#### Find best parting planes

The search tries pull directions all round the part and, for each, plane heights along it. Each
option is ranked by how much material the two drafted halves would add to the part (the
undercuts filled in, plus the draft): the less, the more of the part's detail the casting keeps.
It runs in the background; **Cancel** stops it.

| Column | Means |
|---|---|
| **Added** | Material the halves add, as a percentage of the part's volume. |
| **Halves** | Height of the top / bottom half, in mm. |
| **Face** | Area of the parting face, in cm². |
| **Tilt** | Angle from the pull direction you had set when the search ran. |

Click an option to use it; the heatmap then shows what will be filled. Hover over one for its
undercut fill and draft volumes separately.

| Setting | What it does |
|---|---|
| **Max height : width** | Never suggest a direction in which the part stands more than this many times taller than its narrowest width in the flask. Keeps the options moldable. |
| **Equal-fit tolerance** | Options whose added material differs by less than this (as % of the part's volume) count as equally good. Among them, the plane goes as near the middle as possible, and bigger parting faces rank first. |

If the draft angle or these settings change after a search, the panel says so: run it again for
up-to-date options.

#### Match parting outlines

Each half is drafted from its own top, so the bottom half's parting face can come out a thin
sliver larger or smaller than the top half's. By default that sliver is left as a small ledge at
the parting line: the other half's sand sits on it, and it molds fine.

With **Match parting outlines** on, a low flange closes the gap instead, so both halves meet the
same outline:

| Setting | What it does |
|---|---|
| **Flange height** | How tall the flange is. Its outer edge is drafted; its top is flat. |
| **Flange max width** | The widest ledge the flange closes. Wider differences, such as a leg only one half reaches the parting line with, are left as a ledge. 0 = automatic (the tallest half × tan(draft angle)). |

---

## Locating pins

Split patterns only. The pins are **blind holes** at the same positions in both halves: push
dowels (or printed pins) into one half, and the other half locates on them.

| Control | What it does |
|---|---|
| **Enabled** | Whether holes are cut at all. |
| **Auto count** | How many pins **Auto place** puts down. |
| **Pin diameter** | The pin you'll use. |
| **Hole depth** | How deep the hole goes into each half. |
| **Clearance** | Added to the hole's diameter, so the pin fits. |
| **Chamfer** | A small bevel at the hole's mouth. |
| **Edge margin** | The least material allowed between a hole and the edge of the parting face. |
| **Auto place** | Places the pins on the parting face, spread as far apart as possible and clear of the edge. |
| **Edit pins** | Click the parting plane to add a pin, drag one to move it, ctrl+click to delete. Esc or **Done** to finish. |
| *Dragging* | A pin can be dragged at any time, without **Edit pins**: press on it and drag. A drag anywhere else still turns the view. The status bar says when the mouse is over a pin. |
| **Clear** | Removes all pins. |

If no pins are placed, they're auto-placed when the pattern is generated.

The pins and holes are drawn on the parting plane at their real size. A pin turns **red**, and
the list under the buttons says why, when it's closer to the edge than the edge margin, or when a
half is too thin there and the hole would break through. **Generate** then asks you to confirm
before going ahead.

---

## Screw holes

For lifting the pattern out of the sand. Each one is a blind **pilot hole** in the face the
pattern is drawn from: drive a screw (or a draw spike) into it, rap the pattern loose and lift
it out by the screw. They work on both pattern types:

- **One-piece:** the holes go up into the pattern's flat base.
- **Split:** the holes go into the parting face of each half (or only one, see **Halves**), at
  the same positions on both, like the pins.

They're sized separately from the locating pins, and placed and edited the same way.

| Control | What it does |
|---|---|
| **Enabled** | Whether screw holes are cut at all. Off by default. |
| **Auto count** | How many holes **Auto place** puts down. |
| **Hole diameter** | The hole's own diameter (3 mm by default). No clearance is added: the screw cuts its thread into the pattern. |
| **Hole depth** | How deep the hole goes into the pattern (into each half, for a split pattern). |
| **Chamfer** | A small countersink at the mouth, to start the screw. |
| **Edge margin** | The least material allowed between a hole and the edge of the face. |
| **Halves** | Split patterns only: both halves, or only the top or bottom one. Each half is drawn from its own half of the flask, so usually both. |
| **Auto place** | One hole goes as near the part's centre of mass as it can, so the pattern lifts level; more are spread as far apart as possible. They keep clear of the edge and of the locating pins, and only go where the pattern is thick enough for the hole. |
| **Edit screw holes** | Click the base (or the parting plane) to add a hole, drag one to move it, ctrl+click to delete. Esc or **Done** to finish. |
| *Dragging* | Like pins, a hole can be dragged at any time. |
| **Clear** | Removes all screw holes. |

If no holes are placed, they're auto-placed when the pattern is generated. If nowhere clear of
the edges is thick enough, they go in the thickest spot, and the log says how deep a hole would
fit there.

The holes are drawn in blue at their real size. One turns **red** when it's too close to the
edge, when the pattern is too thin there and the hole would break through, or when it overlaps
a locating pin. **Generate** then asks you to confirm before going ahead.

On a one-piece pattern with an [irregular parting line](#irregular-parting-line), the recesses
are open underneath, so they don't count as part of the base: the holes keep clear of them.

---

## Irregular parting line

One-piece patterns only. Some parts have pockets that open on their underside: the inside of a
cup turned upside down, the gap under an arch. Normally the pattern fills them in. With an
irregular parting line, chosen recesses are **kept open**, and the drag sand fills them, forming
a green-sand core. The parting line then follows the edge of the recess instead of staying flat.

The recess walls get **reverse draft**: the recess widens toward its opening, so the sand core
releases as the pattern lifts.

A recess can also be open to the side: the underside of a lug or flange that stands off the
plate. There the parting line steps up to the underside and carries on at that height around
it, so the walls above are drafted down to the step, not on down to the plate, and no lip is
left hanging around the open space. A [hole you fill](#holes-to-divots) that comes out
through such an underside is filled down to it, and the space below stays open.

| Setting | What it does |
|---|---|
| **Enabled** | Use the selected recesses. Turned on for you when you start selecting. |
| **Recess draft** | The reverse draft on the recess walls, in degrees. |
| **Min wall** | Warns when the material around a recess gets thinner than this. |
| **Flood angle** | When selecting, faces within this angle of straight down are included. |

### Selecting recesses

Click **Select recesses**, then:

| Mode | How |
|---|---|
| **Flood** | Click the ceiling of a recess: it and all the connected downward-facing faces become a new recess. Shift+click adds to the selected recess; ctrl+click removes. |
| **Brush** | Drag to paint faces into the selected recess; ctrl+drag erases. The **px** slider sets the brush size. |

**Auto-detect** finds the downward-facing areas that open to the floor and shows them as
candidates: **Accept all** to keep them, or **Dismiss**. Nothing is used until you accept it.

Each recess is listed with its face count. Untick one to leave it out without losing it, click
one to select it for adding to, or **x** to delete it. **Clear all recesses** removes them all.

---

## Holes to divots

A small hole can't be cast: the sand that would form it is too thin to survive. Holes you
pick here are filled in, and each open end that faces the pull direction gets a **divot**
instead: a rounded dip that centres a drill, so the hole can be drilled in the casting.

By default a divot is a rounded dip as wide as the hole and a quarter of its diameter
deep. It's cut before the pattern's surface is rebuilt, so the smoothing softens its rim
like every other edge. It opens toward the pull direction, so it comes out of the sand:
on a sloping surface its uphill side gets the draft angle instead of an overhang. It
never reaches wider than the hole, so a countersink or wall around the hole is left as
it is.

| Control | What it does |
|---|---|
| **Divots** | Leave a divot at each open end. Off: the holes are only filled. |
| **Divot depth** | Depth as a fraction of the hole's diameter (default 0.25): 0.5 is a half-sphere, less is a shallower dip of the same width. |
| **Both sides** | Also put a divot at an end that faces *away* from the pull direction, where it comes out in the pattern's underside: the flat base of a one-piece pattern, or the ceiling of a kept recess (see below). Off by default. |
| **Select holes** | Click the inside wall of a round hole to pick it; ctrl+click a picked hole to drop it. Esc or **Done selecting** to finish. |
| **Clear all** | Drops every hole. |

Picked holes are drawn in teal, with a ring at each open end: teal where a divot will go,
grey where it can't. An end gets no divot when it faces more than 60° away from the pull
direction (for a split pattern, from its own half's pull direction), such as a hole in a
side wall, or the far end of a hole through a one-piece pattern. Each hole is listed with
its diameter, whether it goes through or is blind, and how many divots it gets, with the
reason under it for any end that gets none; the log says the same when the pattern is
generated.

With **Both sides** on, an end facing down gets a divot too, if it's in the pattern's
underside, where the other mold half's sand meets it:

- **The base of a one-piece pattern:** the far end of a through hole. The divot opens
  downward, so the cope's sand fills it, and the hole can be drilled from either side. Not
  when **Cut at floor** is off: the base is then buried in the plinth.
- **The ceiling of a kept recess** (an [irregular parting line](#irregular-parting-line)):
  for example a bolt hole through a lug that stands off the plate. The space under the lug
  stays open, and the divot opens down into it.

Elsewhere a downward end still gets none: the pattern is filled in below it, or, on a split
half, it faces back into the half as an undercut.

Only round holes can be picked: a click on anything else (a flat face, a groove, a peg)
says why in the log. Works for holes at any angle, blind or through, in CAD-style and
sculpted meshes alike.

---

## Detail preview

A full-resolution run of a whole part can take a long time. A detail preview runs the **final
settings** over just a small area, so you can see how its fine features turn out first.

1. Open the **Detail preview** panel and click **Select area**. The tile grid is drawn on the
   parting plane (or the base).
2. Drag across the grid to choose tiles. The area is made of whole tiles, so it comes out exactly
   as it will in the final pattern.
3. Click **Generate detail**. The result is saved as `<output>_detail.stl` and shown in place on
   the part.

The panel shows how many tiles are selected (per half, for a split pattern). **Clear** removes
the selection.

---

## Generating

| Button | What it does |
|---|---|
| **Preview** | A quick, coarse run (0.3 mm voxels and 45 mm tiles by default: Settings → Preview) to check the setup. Saved as `<output>_preview.stl`, so it never overwrites the final pattern. |
| **Generate pattern** | The full run, at the voxel size you set. Called *Generate split pattern* for split patterns. |
| **Cancel** | Stops the run and its worker processes. |

The progress bar and log follow each stage. When the run finishes, the viewport switches to the
**Result**; the **Input / Result** toggle at the top of the viewport switches back. The toggle only
appears once there's a result to show.

The output file is set in the **Output** box (or **...** to browse). It defaults to
`<mesh name>_pattern.stl` next to the mesh, or next to the project once it's saved. Split
patterns are saved as `<output>_top.stl` and `<output>_bottom.stl`, each lying on its parting
face, ready to print.

---

## Settings

The **Settings** tab has every pipeline setting, in collapsible sections. Each has a tooltip,
and **«** resets it to its default. A setting that does nothing in the current setup is hidden:
for example, the fixed Poisson depth only appears when *Match voxel size* is off.

Settings are layered, each layer overriding the one before:

1. SplitMold's built-in defaults.
2. **Your own defaults:** *Save as my defaults* (or Settings → Save current settings as my
   defaults) stores the current settings for every new part.
3. The project: any setting you change is saved with it.

*Reset all* (or Settings → Reset all to defaults) goes back to the built-in defaults.

### Draft

| Setting | Default | What it does |
|---|---|---|
| Voxel size | 0.1 mm | Resolution of the voxel grid. |
| Draft angle | 6° | Taper on the walls. |
| Smoothing XY / Z | 1.5 / 0.3 voxels | Blur across and between layers before surfacing. More XY smoothing rounds off voxel steps on walls; Z smoothing softens the layer lines. |
| Extra floor layers | 10 | Grid layers below the part's base. With *Cut at floor* off, this is the depth of the plinth under the pattern. |
| Cut at floor | on | Cut the pattern flat at the part's base. Off keeps a drafted plinth below it. Split patterns are always cut at the parting plane. |

### Tiling

| Setting | Default | What it does |
|---|---|---|
| Tile size | 15 mm | The part is cut into tiles this size, processed in parallel. Bigger tiles use more memory per worker. |
| Parallel workers | this PC's thread count | How many tiles are processed at once. Memory use grows with it: lower it if the PC runs out of RAM. |
| Overlap safety | 1.25× | Tiles overlap by the most the draft can grow, times this. |

### Preview

| Setting | Default | What it does |
|---|---|---|
| Preview voxel size | 0.3 mm | Voxel size for **Preview**. |
| Preview tile size | 45 mm | Tile size for **Preview**. Coarser voxels allow bigger tiles for the same memory: 3× the voxel, 3× the tile. |

### Combine and triangle reduction

| Setting | Default | What it does |
|---|---|---|
| Method | partition | *partition*: each tile keeps its own triangles and the seams are welded. Fast and light. *boolean*: union the tiles; slower, and used automatically if the seams don't close. |
| Batch size | 16 | *boolean* only: tiles unioned per batch. |
| Triangle reduction | on | *boolean* only: merge flat voxel faces before the union, losslessly, to speed it up. |

### Reconstruction

| Setting | Default | What it does |
|---|---|---|
| Enabled | on | Poisson-rebuild and smooth the combined mesh. Off leaves the voxel surface. |
| Match voxel size | on | Picks the rebuild's resolution from the voxel size and the part's size, so it keeps the detail the voxels have. |
| Rebuild cell size | 1.5 voxels | The rebuild's finest cell. 1 keeps all of the voxel detail; 2 is about 4× lighter and a little softer. |
| Points per cell | 2 | Surface samples per finest cell. Above about 2 adds time but no accuracy. |
| Max sample points | 60,000,000 | A cap on the samples (each uses about 100 bytes of RAM while rebuilding). |
| Sample points, Poisson depth | 1,000,000, 10 | Used instead when *Match voxel size* is off. Each depth step halves the finest cell (part size × 1.1 / 2^depth). |
| Point sampler | uniform | *uniform* is near-instant; *poisson_disk* spaces the points evenly but is far slower. |
| Density trim | 0 | Drops this fraction of the lowest-density vertices. |
| Feature angle | 45° | Edges sharper than this are kept sharp while smoothing. |
| Smoothing / Polish iterations | 30 / 5 | Passes of feature-preserving smoothing, then of boundary polishing. |
| Pin base height | 0.5 mm | Vertices this close to the base aren't smoothed, so the base stays flat. |

### Files

| Setting | Default | What it does |
|---|---|---|
| Work folder | empty | Where the intermediate files go. Empty: `<output>_work` next to the output. |
| Rebuild Python | empty | A different Python to run the rebuild step in, if Open3D needs one. Empty: the app's own. Only for running from source. |
| Keep intermediates | on | Keep the work folder after a run. Off deletes it. |

The pattern type, irregular parting line, split, pin and divot settings are on the Prepare
tab, next to the tools that use them.

---

## Choosing a resolution

> **Start with Preview, then a coarse voxel size.** At 0.1 mm, a 200–300 mm part can take up to
> an hour on a 6-core laptop. Time grows roughly with the cube of the resolution: halving the
> voxel size makes a run about 8× slower, and uses about 8× the memory per tile.

- **Preview** (0.3 mm) to check the orientation, parting plane and pins.
- **Detail preview** at your final voxel size over the finest features, to see whether they
  survive.
- **0.2–0.3 mm** is enough for most sand castings: the sand itself doesn't hold much finer
  detail.
- **0.1 mm** for small parts or fine surface detail.

If a run runs out of memory, lower **Parallel workers** or **Tile size**.

---

## Files: projects, outputs and work files

### Projects

A project (`.splitmold`) saves the mesh's path, its units and scale, the orientation and
parting plane, the recesses, the pins, the screw holes, the holes to fill, and every setting you've changed. It doesn't contain the
mesh itself, so keep the mesh where it is.

When a project is saved in a new folder, the output moves next to it. Projects from the app's
earlier name (`.dmsproj`) still open, and are saved as `.splitmold`.

### Outputs

| File | What |
|---|---|
| `<name>.stl` | A one-piece pattern. |
| `<name>_top.stl`, `<name>_bottom.stl` | A split pattern's halves. |
| `<name>_preview…` | A Preview's result. |
| `<name>_detail…` | A Detail preview's result. |

### Work files

Intermediate files go in `<name>_work/` next to the output (or the *Work folder* setting):

| Path | Contents |
|---|---|
| `tiles/`, `processed/`, `reduced/` | Each tile at each stage (in `top/` and `bottom/` for split patterns). |
| `combined.stl` | The tiles welded back together, before the rebuild. |
| `debug_combine/` | Intermediate results of a *boolean* combine. |
| `job_settings.toml` | The exact settings the run used. |

---

## Controls at a glance

| Input | Does |
|---|---|
| Right-drag | Orbit |
| Middle-drag, or Shift+right-drag | Pan |
| Wheel | Zoom |
| `F` (mouse over the viewport) | Zoom to fit |
| `O` (mouse over the viewport) | Perspective / orthographic |
| Left button | The active tool (picking a face, selecting recesses or holes, editing pins, selecting a detail area) |
| Left-drag on a pin | Move the pin (with no tool active) |
| `Esc` | Leave the active tool |
| `Ctrl+O` | Open mesh |
| `Ctrl+S` | Save project |

While a tool is active, the status bar says what to click. Help → Controls shows this list in
the app.
