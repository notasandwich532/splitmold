# Command line

Everything the **Generate** button does can be run without the window, for batch jobs or to
run SplitMold on another machine.

In the Windows download the command line is `splitmold-cli.exe`, next to `SplitMold.exe`. From
source it's `python -m splitmold`. The examples below use `splitmold-cli`.

## Commands

| Command | Does |
|---|---|
| `splitmold-cli run [settings.toml] [options]` | Runs the pipeline. |
| `splitmold-cli defaults` | Prints every setting with its default, as a starting point for a settings file. |
| `splitmold-cli gui [mesh or project]` | Opens the app (the same as `SplitMold.exe`). |

`SplitMold.exe part.stl` or `SplitMold.exe part.splitmold` opens the app with that mesh or
project loaded.

## `run`

```bash
splitmold-cli run --input part.stl --output part_pattern.stl
splitmold-cli run settings.toml                     # input and output from the file
splitmold-cli run settings.toml --split --plane 0,0,25,0,0,1
splitmold-cli run settings.toml --scale 1.013       # with 1.3% shrinkage allowance
```

| Option | Does |
|---|---|
| `settings.toml` | A settings file (see below). Optional: without one, the defaults are used. |
| `--input IN` | The mesh to make a pattern of (STL, OBJ, PLY or 3MF). Overrides `mesh.input_file`. |
| `--output OUT` | The pattern to write. Overrides `mesh.output_file`. Split patterns are written as `OUT_top.stl` and `OUT_bottom.stl`. |
| `--split` | Make a split pattern (the same as `split.enabled = true`). |
| `--plane px,py,pz,nx,ny,nz` | The parting plane (or, for a one-piece pattern, the base): a point on it, and its normal, which is the pull direction of the top half. In the mesh's own coordinates, after `--scale`. Without it, the mesh is used as it is, with the plane at z = 0 and the pull along +Z. |
| `--scale F` | Resize the mesh by this factor first: `1000` for a mesh in metres, `25.4` for inches, `1.5` for 150%. |
| `--pins "x,y;x,y;..."` | Pin positions on the parting plane, in mm in the plane's frame. Without it, pins are auto-placed. |
| `--screws "x,y;x,y;..."` or `--screws auto` | Turns on screw holes (`screws.enabled = true`) at these positions, or auto-placed. The positions are on the parting plane of a split pattern, or on the base of a one-piece one, in mm in the plane's frame. |
| `--auto-recess` | Irregular parting line: keep every underside recess that auto-detect finds open. |
| `--region x0,x1,y0,y1` | Detail preview: process only the tiles covering this rectangle (mm, in the plane's frame). |
| `--resume` | Reuse the tiles already processed in the work folder, to finish an interrupted run. |
| `--no-user-defaults` | Ignore the defaults you saved in the app; use only the built-in defaults and the settings file. |

The progress is printed as `[ 42.0%] stage`, followed by the log. The exit code is 0 on success,
1 if the pipeline fails, 2 for bad arguments, and 130 if it's interrupted (`Ctrl+C`, which also
stops the worker processes).

## Settings files

A settings file is TOML, with the same sections and keys as the app's Settings tab. It only
needs the settings you want to change; everything else comes from your saved defaults (unless
`--no-user-defaults`), then the built-in ones.

```toml
[mesh]
input_file  = "frog.stl"           # relative paths are relative to this file
output_file = "out/frog_pattern.stl"

[voxel]
voxel_size      = 0.2
draft_angle_deg = 4.0

[split]
enabled = true

[pins]
count    = 3
diameter = 5.0
```

`splitmold-cli defaults` prints all the keys with their defaults. What each one does is in
[features.md → Settings](features.md#settings). Every run also writes the settings it used to
`job_settings.toml` in its work folder.

### Getting a plane from the app

The easiest way to find a good `--plane` is to set the parting plane up in the app and save the
project: a `.splitmold` file is JSON, and its `plane_point` and `plane_normal` are the six numbers
`--plane` takes. Its `scale` (the mesh units: 1 for mm, 10 for cm, 1000 for m, 25.4 for inches)
times its `user_scale` gives the `--scale`.

## Running a single stage

Each stage of the pipeline can also run on its own, for testing:

```bash
splitmold-cli -m splitmold.core.voxel_draft --help
python -m splitmold.core.rebuild --help             # from source
```

The stages are `voxel_draft`, `reduce`, `combine` and `rebuild`. This is how the pipeline runs
its own worker processes.
