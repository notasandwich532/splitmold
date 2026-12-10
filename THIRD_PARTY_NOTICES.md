# Third-party software

SplitMold is free software under the GNU General Public License, version 3 or (at your option)
any later version (see `LICENSE`). It's built on, and its Windows download includes, the
following, each under its own licence. In the download, their licence texts are in `licenses/`.

| What | Used for | Licence |
|---|---|---|
| [Open3D](https://www.open3d.org) | the Poisson surface rebuild and smoothing | MIT |
| [manifold3d](https://github.com/elalish/manifold) | cutting the halves, booleans, pin holes | Apache-2.0 |
| [trimesh](https://trimesh.org) | loading, saving and inspecting meshes | MIT |
| [NumPy](https://numpy.org) | arrays throughout | BSD-3-Clause |
| [SciPy](https://scipy.org) | voxel morphology, smoothing, distance transforms | BSD-3-Clause |
| [scikit-image](https://scikit-image.org) | marching cubes | BSD-3-Clause |
| [Shapely](https://github.com/shapely/shapely), [Rtree](https://github.com/Toblerity/rtree), [mapbox-earcut](https://github.com/skogler/mapbox_earcut_python) | cross-sections and triangulating cut faces (through trimesh) | BSD-3-Clause, MIT, ISC |
| [GEOS](https://libgeos.org) (inside Shapely) | the geometry behind Shapely | LGPL-2.1 |
| [Dear PyGui](https://github.com/hoffstadt/DearPyGui) | the user interface | MIT |
| [moderngl](https://github.com/moderngl/moderngl) and glcontext | the 3D viewport | MIT |
| [platformdirs](https://github.com/tox-dev/platformdirs) | where your saved defaults are kept | MIT |
| [Python](https://www.python.org) (CPython, with its standard library, including Tk for the file dialogs) | running the program | PSF License |
| Microsoft Visual C++ runtime (Windows download only) | running the program | Microsoft's redistributable licence |

The libraries above bring their own dependencies (such as OpenBLAS in NumPy and SciPy, and TBB in
Open3D), whose licences come with them in the download.

GEOS is linked dynamically: Shapely's `geos` DLLs in the download are unmodified and can be
swapped for other builds of the same version. GEOS's source is at https://libgeos.org.

PyInstaller (GPL-2.0-or-later, with an exception for the programs it builds) packages the Windows
download, and pytest is used by the tests; neither is part of SplitMold itself.
