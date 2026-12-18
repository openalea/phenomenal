# -*- python -*-
#
#       Copyright INRIA - CIRAD - INRA
#
#       Distributed under the Cecill-C License.
#       See accompanying file LICENSE.txt or copy at
#           http://www.cecill.info/licences/Licence_CeCILL-C_V1-en.html
#
#       OpenAlea WebSite : http://openalea.gforge.inria.fr
#
# ==============================================================================
"""
Modules to display calibration result
"""

# ==============================================================================




import math

import cv2
import numpy

from matplotlib import pyplot as plt

from .image import _imshow
# ==============================================================================

__all__ = [
    "show_camera_pose",
    "show_detections",
    "show_detection_summary",
    "show_identification",
    "show_tracks",
    "show_image_with_chessboard_corners",
    "show_chessboard_3d_projection_on_image",
]

# ==============================================================================


def show_detections(images, detections, views=None, ncols=2, size=6):
    """Show the chessboard corners found on images of cameras

    Each chessboard is drawn as the line through its corners, in their order, with its first
    corner as a yellow dot.

    Parameters
    ----------
    images : dict
        {camera: {rotation: image}}, as `openalea.phenomenal.data.chessboard_images` gives them
    detections : dict
        {camera: {rotation: [corners, ...]}}, the (u, v) corners of the chessboards found on each
        image, as `openalea.phenomenal.calibration.detect_boards` gives them
    views : list of (camera, rotation), optional
        the images to show. By default, all the images of `detections` that are in `images`
    ncols : int
        number of images per row
    size : float
        width of each image in the figure (inches)

    Returns
    -------
    matplotlib.figure.Figure
    """
    if views is None:
        views = [(camera, rotation) for camera, found in detections.items()
                 for rotation in found if rotation in images.get(camera, {})]
    if not views:
        raise ValueError("no image to show: no detection is on an image given")
    ncols = min(ncols, len(views))
    nrows = math.ceil(len(views) / ncols)
    figure, axes = plt.subplots(nrows, ncols, figsize=(size * ncols, size * nrows), squeeze=False)
    for ax in axes.flat[len(views):]:
        ax.axis("off")
    for ax, (camera, rotation) in zip(axes.flat, views):
        found = detections.get(camera, {}).get(rotation, [])
        _imshow(ax, images[camera][rotation])
        for k, corners in enumerate(found):
            corners = numpy.asarray(corners, dtype=float).reshape(-1, 2)
            ax.plot(*corners.T, ".-", markersize=2, linewidth=0.7)
            ax.plot(*corners[0], "o", color="yellow", markersize=4)
        ax.set_title(f"{camera}, rotation {rotation}: {len(found)} chessboard(s)")
        ax.axis("off")
    figure.tight_layout()
    return figure


def show_detection_summary(detections, ax=None):
    """Show how many chessboards are found on the images of each camera, along the rotation

    A camera with several images is shown at all the rotations of its step (the median step
    between its images), so that the images where none is found, or missing, show as 0. A camera
    with a single image is shown at its rotation only. More chessboards than expected, or an
    irregular step, tell a problem in the acquisition.

    Parameters
    ----------
    detections : dict
        {camera: {rotation: [corners, ...]}}, as `openalea.phenomenal.calibration.detect_boards`
        or `load_detections` give them
    ax : matplotlib Axes, optional

    Returns
    -------
    the Axes
    """
    if ax is None:
        ax = plt.figure(figsize=(6, 2.5)).gca()
    most = 0
    for k, (camera, views) in enumerate(detections.items()):
        found = {float(r): len(boards) for r, boards in views.items()}
        if len(found) > 1:
            step = float(numpy.median(numpy.diff(sorted(found))))
            rotations = numpy.arange(min(found) % step, 360, step)
            counts = [found.get(float(r), 0) for r in rotations]
            ax.plot(rotations, counts, ".", color=f"C{k}", markersize=4,
                    label=f"{camera}: {len(found)} images, every {step:g} degrees")
        else:
            rotations, counts = list(found), list(found.values())
            ax.plot(rotations, counts, "o", color=f"C{k}", markersize=6, label=f"{camera}: {len(found)} image")
        most = max([most] + list(counts))
    ax.set_yticks(range(most + 1))
    ax.set_xlim(-5, 365)
    ax.set_xlabel("rotation (degrees)")
    ax.set_ylabel("chessboards found")
    ax.legend(fontsize=8)
    return ax


def show_identification(board_tracks, camera, rotation=0, image=None, ax=None):
    """Show which chessboard is which on an image of a camera

    A dot at the centre of each chessboard found on the image, with its name ("?" while it can
    still be one of several). A chessboard has the same colour on all the cameras (grey while it
    has no name).

    Parameters
    ----------
    board_tracks : openalea.phenomenal.calibration.BoardTracks
    camera : str
    rotation : float
        rotation (degrees) of the turntable when the image was taken
    image : array, optional
        the image, drawn below
    ax : matplotlib Axes, optional

    Returns
    -------
    the Axes
    """
    if ax is None:
        ax = plt.figure(figsize=(7, 6)).gca()
    if image is not None:
        _imshow(ax, image)
    colors = {name: f"C{k}" for k, name in enumerate(board_tracks.boards)}
    found = 0
    for track, name in zip(board_tracks.tracks(camera), board_tracks.names(camera)):
        views = [corners for r, corners in track.items() if float(r) == float(rotation)]
        if not views:
            continue
        found += 1
        centre = views[0].mean(axis=0)
        color = colors.get(name, "gray")
        ax.plot(*centre, "o", color=color, markersize=8, markeredgecolor="white")
        ax.annotate(name or "?", centre, color=color, fontsize=12, fontweight="bold",
                    textcoords="offset points", xytext=(8, 8),
                    bbox=dict(boxstyle="round", facecolor="white", alpha=0.7, edgecolor="none"))
    if image is None:
        width, height = board_tracks.image_size(camera)
        ax.set_xlim(0, width)
        ax.set_ylim(height, 0)
        ax.set_aspect("equal")
    ax.set_title(f"{camera}, rotation {rotation:g}: {found} chessboard(s)")
    return ax


def show_tracks(board_tracks, camera, ax=None):
    """Show the tracks of a camera in 3D: the corners on the images (u, v) along the rotation

    The rotation acts as time: a track is a regular tube, and a gap, a jump or a kink tells a
    missing image, a wrong detection or a wrong rotation. A track that goes on through 0 degrees
    starts below 0. The rotation axis covers a full turn, so that the plots of several cameras
    compare (a camera with a single image shows a flat layer at its rotation).

    Parameters
    ----------
    board_tracks : openalea.phenomenal.calibration.BoardTracks
    camera : str
    ax : matplotlib Axes, optional
        where to draw, for example one of ``plt.subplots(1, 2)`` to show two cameras side by side.
        Axes that are not 3D are replaced by 3D ones at the same place

    Returns
    -------
    the Axes3D
    """
    if ax is None:
        ax = plt.figure(figsize=(7, 6)).add_subplot(projection="3d")
    elif ax.name != "3d":
        figure, place = ax.figure, ax.get_subplotspec()
        ax.remove()
        ax = figure.add_subplot(place, projection="3d")
    lowest = 0
    for k, (track, name) in enumerate(zip(board_tracks.tracks(camera), board_tracks.names(camera))):
        rotations = numpy.unwrap(list(track), period=360)  # in the order of the track: 357 then 360, not 0
        if rotations[-1] >= 360:
            rotations -= 360
        lowest = min(lowest, rotations[0])
        for rotation, corners in zip(rotations, track.values()):
            ax.plot(corners[:, 0], corners[:, 1], rotation, ".", color=f"C{k}", markersize=0.5)
        centres = numpy.array([corners.mean(axis=0) for corners in track.values()])
        first, last = list(track)[0], list(track)[-1]
        ax.plot(*centres.T, rotations, ".-", color=f"C{k}", markersize=2,
                label=f"track {k} ({name or '?'}): {len(track)} images, from {first:g} to {last:g} degrees")
    ax.set_zlim(lowest, 360)
    ax.invert_yaxis()  # v downwards, as on the images
    ax.set_xlabel("u (pixels)")
    ax.set_ylabel("v (pixels)")
    ax.set_zlabel("rotation (degrees)")
    ax.set_box_aspect(None, zoom=0.85)  # room for the labels, which a tight figure would cut
    ax.set_title(f"{camera}: tracks")
    ax.legend(fontsize=8)
    return ax


def show_camera_pose(calibration, board_tracks=None, rotation=0, ax=None):
    """Show where the cameras and the chessboards of a calibration are, seen from above

    The view is the world frame from above (see `Calibration`): the cameras of the calibration
    (the reference camera in black, the others in grey), the chessboards before the turntable
    rotates, and the axis of rotation (+). If the reference camera is not placed (calibrated
    from a single image: see `Calibration.is_placed`), there is no world frame: with
    board_tracks, the chessboards found on its image are shown in its own frame instead (X along
    the width of the images, Y along their height, the camera at the origin), placed from their
    corners and the focal length. Without board_tracks, the plot only says that the camera is
    not placed.

    Parameters
    ----------
    calibration : openalea.phenomenal.calibration.Calibration
        for example the result of `estimate_camera_layout`, or of the calibration of several cameras
    board_tracks : openalea.phenomenal.calibration.BoardTracks, optional
        the tracks the calibration is made from: needed for a camera that is not placed. It also
        gives the colours of the chessboards (in the order they are declared, as
        `show_identification`)
    rotation : float
        rotation (degrees) of the image used for a reference camera that is not placed
    ax : matplotlib Axes, optional

    Returns
    -------
    the Axes
    """
    if ax is None:
        ax = plt.figure(figsize=(5, 5)).add_subplot()
    order = list(board_tracks.boards) if board_tracks is not None else []
    order += [t for t in calibration._targets if t not in order]
    colours = {name: f"C{k}" for k, name in enumerate(order)}
    camera = calibration.reference_camera
    if calibration.is_placed(camera):
        for name, other in calibration._cameras.items():
            if other.placed:
                ax.plot(other._pos_x, other._pos_y, "s", color="k" if name == camera else "grey")
                ax.annotate(f"{name} camera", (other._pos_x, other._pos_y), textcoords="offset points", xytext=(5, 5),
                            color="k" if name == camera else "grey")
        for name in calibration._targets:
            xyz = calibration.get_target_points(name)
            ax.plot(*xyz[:, :2].T, ".", color=colours[name], markersize=2, label=f"chessboard {name}")
        ax.plot(0, 0, "k+", markersize=15)
        ax.set_xlabel("X")
        ax.set_ylabel("Y")
        ax.set_title(f"seen from above (reference camera: {camera})")
    elif board_tracks is not None:
        from ..calibration.boards import _rotation_key
        from ..calibration.turntable import estimate_poses

        key = _rotation_key(rotation)
        points = next(iter(board_tracks.boards.values())).points
        names = board_tracks.names(camera)
        ax.plot(0, 0, "ks")
        ax.annotate(f"{camera} camera", (0, 0), textcoords="offset points", xytext=(5, 5))
        found = 0
        for k, track in enumerate(board_tracks.tracks(camera)):
            if key not in track:
                continue
            (rvec, tvec), _ = estimate_poses({key: track[key]}, points, board_tracks.focal_length(camera),
                                             board_tracks.image_size(camera))[key]
            xyz = points @ cv2.Rodrigues(rvec)[0].T + numpy.ravel(tvec)
            name = names[k]
            ax.plot(*xyz[:, :2].T, ".", color=colours.get(name, "grey"), markersize=2,
                    label=f"chessboard {name or '?'} (track {k}), at {numpy.ravel(tvec)[2]:.0f} from the camera")
            found += 1
        ax.invert_yaxis()  # Y downwards, as on the images
        ax.set_xlabel("X (width of the images)")
        ax.set_ylabel("Y (height of the images)")
        ax.set_title(f"{camera}: not placed, its frame (rotation {rotation:g}: {found} chessboard(s))")
    else:
        ax.text(0.5, 0.5, f"camera {camera} is not placed\n(its focal length only)", ha="center", va="center",
                transform=ax.transAxes)
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_title(f"{camera}: not placed")
        return ax
    ax.axis("equal")
    if ax.get_legend_handles_labels()[0]:
        ax.legend(fontsize=8)
    return ax


def show_image_with_chessboard_corners(image, corners, name_windows=""):
    img = image.copy()

    corners = corners.astype(int)
    img[corners[:, 0, 1], corners[:, 0, 0]] = [0, 0, 255]

    plt.title(name_windows)
    plt.imshow(img)
    plt.show()


def show_chessboard_3d_projection_on_image(
    image, points_2d_1, points_2d_2, figure_name=""
):
    img = image.copy()

    points_2d_1 = points_2d_1.astype(int)
    img[points_2d_1[:, 0, 1], points_2d_1[:, 0, 0]] = [0, 0, 0]

    for x, y in points_2d_2:
        img[int(y), int(x)] = [255, 0, 0]

    img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)

    plt.figure(figure_name)
    plt.imshow(img)
    plt.show()
