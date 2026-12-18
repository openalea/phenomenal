# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).


## [Unreleased]
### Added
* `display.show_detections` shows the chessboard corners found on images of cameras (the output of `detect_boards`), with the order of the corners; `display.show_detection_summary` how many are found on each image, along the rotation; `display.show_identification` shows which chessboard of a `BoardTracks` is which on an image of a camera (its centre and its name), and `display.show_tracks` its tracks in 3D (u, v and rotation). `display.show_camera_pose` shows where the cameras of a calibration (the reference one in black) and the chessboards are, seen from above, or, if the reference camera is not placed, the chessboards found on one of its images, in the frame of the camera.
* Turntable calibration, step 1, on the images alone: the chessboards are declared once (`Board`: name, shape, square size), with hints that tell which is which on the images of a camera when several look the same: a rotation where it is the only one seen (`seen`), its position on the image relative to the others (`cardinal`: top, bottom-left...), or its height on the images (`level`). `detect_boards` finds the corners of the chessboards declared on the images, and `track_boards` links them from one image to the next, estimates the focal length of each camera and names the tracks with the hints (`name_tracks`), giving a `BoardTracks` (saved in JSON). `Board` and `BoardTracks` are in the module `calibration.object`. The module `calibration.boards` has the functions that use them, and the algorithms, with plain inputs: `detect_checkerboards` (moved from `calibration.chessboard`), `track` (across a full turn) and `estimate_focal_length` (Zhang's method: one chessboard turning is enough). With `calibration.object`, it only needs NumPy, SciPy and OpenCV, so that it can be copied where the images are taken, to check them. `Chessboard.corner_orders` and `Chessboard.front_corners` call `boards.corner_orders` and `boards.front_corners`. `dump_detections` and `load_detections` save the corners found on the images (JSON), and `detections_from_tracks` gives them back from tracks. The tutorial `Calibration_boardtracks` shows this step.
* Turntable calibration, step 2, one camera: `estimate_camera_layout` (or `estimate_camera_layouts` for all of them) finds, with no fit, the axis of rotation, the camera and the chessboards from a `BoardTracks`, and names the chessboards after their tracks (a chessboard left gets the name left). Its result is a layout, the start of the bundle adjustment: a `Calibration` with one camera, the reference of its world frame (in the `image` frame convention for a camera within 5 degrees of the axis), with the focal length of the `BoardTracks`. Its `layout_quality` reports how well the images tell it (detections identified and rejected, error of the projections, ambiguity between the scene and the scene with depth reversed, margin of the identification, inclination, distance to the axis) and what to look at, also given as warnings; for a camera whose images do not tell the axis (a single image), the camera is not placed (`Calibration.is_placed`) and has its focal length only. They are in the module `calibration.turntable`, with the algorithms they use: `estimate_poses`, `estimate_turntable`, `rank_solutions` (between the scene and the scene with depth reversed), `single_camera_layout`, and `turntable_layout` that does them all. Which detection is which chessboard, and which fit none (for example images whose rotation is wrong), is `identify`, in the module `calibration.identification`, which the next steps will use too. The tutorial `Calibration_camera_poses` shows this step.
* Turntable calibration, step 2, all the cameras: `complete_layout` brings the layouts of the cameras alone into the world frame of a reference camera, with no fit: a camera placed by its own images by superimposing its chessboards on those already known (`match_targets`), a camera whose images do not tell the axis of rotation (a single image) from the chessboards already known (`place_camera`, by perspective-n-point). The names of the tracks tell which chessboard is which between cameras; names that the images show to contradict each other raise an error, and chessboards that no track names get the names left, in the order in which they face the reference camera. The approximate angles of a camera (rotation to south and inclination, see `camera_angles`) can be given by hand, to choose between positions that the images do not tell apart. Its `layout_quality` reports, for each camera, how it is placed and how certain it is, the identification of its detections in the layout, and what to look at: an ambiguous position, a camera placed by few images among chessboards almost symmetric around the axis, as in the PhenoArch cabins, or a camera that cannot be placed. They are in the module `calibration.layout`.
* `Calibration.rename_targets` (and `CalibrationSolver.rename_targets`, which also renames the image points). `Calibration.dump` saves the target points, and its layout quality.
* `data.image_points` has an `all_rotations` option.
* `Scene.get_actor_from_polylines`, `Scene.add_actor_from_polylines` and `show_polylines` to display polylines with VTK.
* `read_pointcloud` to load the point positions of a text file.
* A `depth` option on `get_projection`, to get (u, v, depth) coordinates.
* `CalibrationSetup.estimate_layout` finds the layout expected by `Calibrator` (inclinations, distances, rotations to south) from a calibration.
* A camera close to the axis of rotation, such as a camera above the turntable, can be the reference camera of a `Calibration`: with `frame_convention='image'`, the world frame is defined by its images (their width is along X+, so that the bottom of the images of a camera looking downwards is towards Y-), instead of its position (at (0, -distance, 0)), which is not defined on the axis. `CalibrationSolver` fits the reference camera accordingly, `set_frame_convention` expresses a calibration in the other convention, and calibrations of the default convention are saved as before.
* `CalibrationSolver.calibrate` has a `max_obliquity` option: images where a target is seen more obliquely are not used, as their corners are less precise. `CalibrationSolver.obliquities` gives the angles, and `CalibrationSolver.oblique` the images excluded. Experimental: on real calibrations it did not improve the result.
* `CalibrationSolver.calibrate` has a `max_error` option: images where the mean distance between the corners of a target and their projections is larger (pixels) are not used, for example a poor detection. `CalibrationSolver.image_errors` gives the distances, and `CalibrationSolver.imprecise` the images excluded.
* `CalibrationSolver.dump` (and `to_dict`) also saves the points the solver is fitted on (target points, image points, images not used), and `CalibrationSolver.load` reads them. `Calibration.to_dict` gives what `Calibration.dump` writes.
* `CalibrationFrame.set_frame` (inverse of `get_frame`) and `Frame.global_frame`.

### Changed
* The documentation shows the 3D views of the notebooks (`display.notebook`, k3d) as k3d snapshots, through the `openalea.widgets.sphinx` extension: k3d 3 widgets cannot show in static pages. The notebooks and `display.notebook` are unchanged, and show k3d widgets in Jupyter.
* Runtime and documentation dependencies are declared with conda (`conda/run_deps.yml`, `doc/doc_deps.yml`) instead of `pyproject.toml`, which no longer has runtime dependencies or extras. Read the Docs now documents the published package, and the installation instructions are only in `README.md`. Binder installs the notebook data and pandas instead of ipyvolume.
* `tracking.display.plot_polylines` uses VTK instead of PlantGL, and blocks until its window is closed.
* `read_image`, `write_image`, `show_image` and `show_images` use OpenCV and Matplotlib instead of PIL, and Pillow is no longer a direct dependency. Images are still RGB (or grayscale), and `read_image` keeps its `'RGB'` and `'L'` flags; without a flag it now returns a NumPy array instead of a PIL image, and it raises an error for an unknown flag or an unreadable file. Non-ASCII paths are supported.
* `segment_reduction` is written in NumPy and uses less memory. The package has no more compiled code, and does not need a compiler to build.
* Multi-view reconstruction filters voxels behind the camera plane, and needs projections with depth: use `get_projection(..., depth=True)`, as `as_image_views` does. Projections without depth raise a `ValueError`.
* `CalibrationSolver.calibrate` uses a robust least squares fit instead of BFGS, and takes less than a second instead of 20 to 90 seconds on PhenoArch calibrations. BFGS stopped before convergence: with the same mean error on the corners (within 0.003 pixel), the focal length and distance of the side camera depended on the starting values, and projections 2 m above the pot could differ by 10 pixels or more. The result no longer depends on them. `verbose` prints one line per iteration.
* `voxels_is_visible_in_image`: `inclusive` now defaults to `True`.
* `get_bounding_box_voxel_projected` takes projected voxel corners (see `project_voxels`), and `integral_image_hits` no longer takes the image size.

### Fixed
* The projections of `Calibration.get_projection` (and `CalibrationCamera.pixel_coordinates`) return `(u, v)` again for a single 3D point, instead of a `(1, 2)` array (since the `depth` option); an array of points still gives one row per point.
* Chessboard detection works with OpenCV 5, that returns corners in an array of another shape: `Chessboard.detect_corners` (with `check_order`) and `detect_checkerboards` (with `recursive=True`) crashed.
* `detect_checkerboards` with `recursive=True` crashed when an image had fewer than `max_items` chessboards.
* `Display.screenshot`, and the `screenshot_filename` option of the `show_*` functions, with recent VTK versions.
* `tolerant_reconstruction` and `multi_tolerant_reconstruction` crashed with their default `clear_outside`, which is now `True`.
* `project_voxels_position_on_image` crashed on voxels whose visible part is a single line of pixels.
* `erode_dilate`, `dilate_erode` and `close` with a `mask` turned the background outside the mask white: since 1.10.0 they used NumPy arithmetic, which wraps around on `uint8` images (0 - 1 = 255). They use OpenCV again, with saturated arithmetic and the original `kernel_shape` meaning and defaults.
* `phenoarch_side_binarization` converts its RGB image to HSV with OpenCV (`cv2.COLOR_RGB2HSV`), so that the hue is in [0, 180] like `hsv_min` and `hsv_max`: since 1.10.0 it used PIL, whose hue is in [0, 255]. The median filter is `cv2.medianBlur` again, and the two binary images are added with saturation (no more 254 values).
* The Binarization tutorial and the PhenoArch wralea routines converted the RGB images of `read_image`/`data` to HSV as if they were BGR (`cv2.COLOR_BGR2HSV`, swapping red and blue); they use `cv2.COLOR_RGB2HSV`. On the tutorial images this changes the binarizations by less than 1%.

## [1.9.5]
### Added
* A `CITATION.cff` file

### Changed
* Unifying docstring style to follow [NumPy](https://numpydoc.readthedocs.io/en/latest/format.html) style.
* Reducing OpenCV dependencies.
* The `setup.py` only handles the Cython extensions. The rest is handled by the `pyproject.toml`. Phenomenal is now installable in [venv](https://docs.python.org/3/library/venv.html)

### Fixed
* Orientation of meshes in notebook.
* Phenotrack citation's formatting in `README.md`.

## [1.9.4]
### Added

- A `pyproject.toml` file.
- This CHANGELOG.md file.
- Phenotrack citation in [README.md](./README.md) (#44). 
- [OpenAlea svg](./doc/_static/openalea_web.svg) logo for documentation.
- More test for the test suite.

### Changed

- The documentation configuration file `conf.py` with [OpenAlea Guidelines](https://openalea.readthedocs.io/en/latest/development/guidelines.html).
- Modernized the test suite.
- Compatibility with numpy 2.0.
- Updated code to respect guidelines.
- Formating source files with [ruff](https://docs.astral.sh/ruff/).

### Fixed

- Updating skan function to more recent versions.
- Removed warning of test files saved with python 2 by saving them again with python 3.
- Fixing location of data for notebook examples.