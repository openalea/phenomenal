from __future__ import division, absolute_import, print_function

import warnings
import json
import math
from copy import deepcopy
import numpy

from .transformations import rotation_matrix, concatenate_matrices, euler_from_matrix
from .frame import Frame, x_axis, y_axis, z_axis

# ==============================================================================

__all__ = ["Calibration",
           "OldCalibration",
           "OldCalibrationCamera",
           "Board",
           "BoardTracks"]


# ==============================================================================

class CalibrationFrame(object):
    """A class for objects with local frames used for calibration

    The object local frame is a translated / rotated transform of the world frame around (fixed) world axis.
    """
    def __init__(self):
        self._pos_x = None
        self._pos_y = None
        self._pos_z = None
        self._rot_x = None
        self._rot_y = None
        self._rot_z = None

    def set_vars(self, d):
        for key, value in d.items():
            setattr(self, key, value)

    def to_json(self):
        d = vars(self)
        return d

    @staticmethod
    def from_json(d):
        cf = CalibrationFrame()
        cf.set_vars(d)
        return cf

    @staticmethod
    def from_tuple(pars):
        cf = CalibrationFrame()
        cf._pos_x, cf._pos_y, cf._pos_z, cf._rot_x, cf._rot_y, cf._rot_z = pars
        return cf

    @staticmethod
    def load(filename):
        with open(filename, 'r') as input_file:
            save_class = json.load(input_file)

        c = CalibrationFrame.from_json(save_class)
        return c

    def dump(self, filename):
        save_class = self.to_json()
        with open(filename, 'w') as output_file:
            json.dump(save_class, output_file,
                      sort_keys=True,
                      indent=4,
                      separators=(',', ': '))

    @staticmethod
    def frame(pos_x, pos_y, pos_z, rot_x, rot_y, rot_z):

        origin = (pos_x, pos_y, pos_z)

        mat_rot_x = rotation_matrix(rot_x, x_axis)
        mat_rot_y = rotation_matrix(rot_y, y_axis)
        mat_rot_z = rotation_matrix(rot_z, z_axis)

        fr_x = Frame(mat_rot_x[:3, :3].T)
        fr_y = Frame(mat_rot_y[:3, :3].T)
        fr_z = Frame(mat_rot_z[:3, :3].T)

        axes = fr_z.global_point(fr_y.global_point(fr_x.global_point((x_axis, y_axis, z_axis))))

        return Frame(axes, origin)

    def get_frame(self):
        return self.frame(self._pos_x, self._pos_y, self._pos_z, self._rot_x, self._rot_y, self._rot_z)

    def set_frame(self, frame):
        """Set position and rotations from a Frame (inverse of get_frame)"""
        self._pos_x, self._pos_y, self._pos_z = (float(x) for x in frame.origin())
        self._rot_x, self._rot_y, self._rot_z = (float(a) for a in euler_from_matrix(frame.rotation_to_global()))

    def get_extrinsic(self):
        extrinsic = numpy.identity(4)
        fr = self.get_frame()
        extrinsic[:3, :3] = fr.rotation_to_local()
        extrinsic[:3, 3] = fr.local_point((0, 0, 0))
        return extrinsic[:3, ]

    @property
    def placed(self):
        """Is the position of the frame known? (a camera with only its focal length is not placed)"""
        return self._pos_x is not None

    def __str__(self):
        if not self.placed:
            return '\tnot placed\n\n'
        out = ''
        out += '\tPosition X : ' + str(self._pos_x) + '\n'
        out += '\tPosition Y : ' + str(self._pos_y) + '\n'
        out += '\tPosition Z : ' + str(self._pos_z) + '\n\n'
        out += '\tRotation X : {} rad / {} deg\n'.format(self._rot_x, numpy.degrees(self._rot_x))
        out += '\tRotation Y : {} rad / {} deg\n'.format(self._rot_y, numpy.degrees(self._rot_y))
        out += '\tRotation Z : {} rad / {} deg\n\n'.format(self._rot_z, numpy.degrees(self._rot_z))

        return out


class CalibrationCamera(CalibrationFrame):
    """A class for calibration of Camera

    The camera is a perfect pinhole camera associated to a calibrationframe allowing its positioning in space.

     Camera and image frames are as depicted in
            https://docs.opencv.org/2.4/modules/calib3d/doc/camera_calibration_and_3d_reconstruction.html

    That is camera frame origin is image center, z-axis points toward the scene (camera optical axis),
    x+ is left-> right along image width, y+ is up->down along image height.
    Image frame origin is top-left, u is left->right along image width, v is up->down along image height
    """
    def __init__(self):
        CalibrationFrame.__init__(self)
        # Camera Parameters
        self._width_image = None
        self._height_image = None
        self._focal_length_x = None
        self._aspect_ratio = None

    @property
    def distance_to_origin(self):
        return numpy.sqrt(self._pos_x ** 2 + self._pos_y ** 2 + self._pos_z ** 2)

    @property
    def pixel_size_at_origin(self):
        """size of pixel (world unit) at world origin"""
        focal = self._focal_length_x * (1 + self._aspect_ratio) / 2
        return self.distance_to_origin / focal

    def distance_to(self, xyz):
        x, y, z = xyz
        return numpy.sqrt((self._pos_x - x) ** 2 + (self._pos_y - y) ** 2 + (self._pos_z - z) ** 2)

    def pixel_size_at(self, xyz):
        focal = self._focal_length_x * (1 + self._aspect_ratio) / 2
        return self.distance_to(xyz) / focal

    def __str__(self):
        out = ''
        fmm = numpy.round(self._focal_length_x / max(self._width_image, self._height_image) * 36)
        out += '\tFocal length X : ' + str(self._focal_length_x) + ' (' + str(fmm) + 'mm)\n'
        out += '\tPixel aspect ratio : ' + str(self._aspect_ratio) + '\n'
        if self.placed:
            out += '\tPixel size at origin : ' + str(self.pixel_size_at_origin) + '\n'
            out += '\tdistance to origin : ' + str(self.distance_to_origin) + '\n'
        if self._width_image is not None:
            out += '\tOptical Center X : ' + str(self._width_image / 2.0) + '\n'
            out += '\tOptical Center Y : ' + str(self._height_image / 2.0)
        else:
            out += '\tOptical Center X : ' + str(self._width_image) + '\n'
            out += '\tOptical Center Y : ' + str(self._height_image)
        out += '\n\n'
        out += CalibrationFrame.__str__(self)

        return out

    @staticmethod
    def pixel_coordinates(point_3d,
                          width_image, height_image,
                          focal_length_x, aspect_ratio, depth=False):
        """ Compute image coordinates of a 3d point positioned in camera frame

        Args:
         - point (float, float, float): a point/array of points in space
                    expressed in camera frame coordinates

        Returns:
        - (u, v) coordinates of point in image in pix
        """
        cx = width_image / 2.0
        cy = height_image / 2.0
        return CalibrationCamera.pixel_coordinates_2(point_3d, cx, cy, focal_length_x, aspect_ratio, depth=depth)

    def get_pixel_coordinates(self, depth=False):
        def pixel_coords(pts):
            return self.pixel_coordinates(pts, self._width_image, self._height_image,
                                          self._focal_length_x, self._aspect_ratio, depth=depth)
        return pixel_coords

    @staticmethod
    def pixel_coordinates_2(point_3d, cx, cy, fx, a, depth=False):
        """ Compute image coordinates of a 3d point

        Args:
         - point (float, float, float): a point in space
                    expressed in camera frame coordinates

        return:
         - (u, v): coordinate of point in image in pix if depth=False (default),
           (u, v, depth) otherwise; an array of them (one row per point) for an
           array of points
        """
        pt = numpy.array(point_3d)
        x, y, z = pt.T
        fy = a * fx

        u = x / z * fx + cx
        v = y / z * fy + cy

        coords = (u, v, z) if depth else (u, v)
        if pt.ndim == 1:  # a single point: (u, v), as before 1.10
            return numpy.array(coords)
        return numpy.column_stack(coords)

    def get_projection(self, depth=False):
        fr_cam = self.get_frame()
        pixel_coords = self.get_pixel_coordinates(depth=depth)

        def projection(pts):
            return pixel_coords(fr_cam.local_point(pts))

        return projection

    def image_shape(self):
        return self._height_image, self._width_image

    def get_intrinsic(self):
        intrinsic = numpy.identity(3)
        fx = self._focal_length_x
        fy = self._focal_length_x * self._aspect_ratio
        cx = self._width_image / 2.
        cy = self._height_image / 2.
        di = numpy.diag_indices(2)
        intrinsic[:2, 2] = (cx, cy)
        intrinsic[di] = (fx, fy)
        return intrinsic

    @staticmethod
    def from_json(save_class):
        c = CalibrationCamera()
        if '_focal_length_y' in save_class:
            fy = save_class.pop('_focal_length_y')
            save_class['_aspect_ratio'] = fy / save_class['_focal_length_x']
        c.set_vars(save_class)
        return c

    @staticmethod
    def load(filename):
        with open(filename, 'r') as input_file:
            save_class = json.load(input_file)
        if 'cam_pos_x' in save_class:
            raise ValueError('Old style calibration should now  be loaded with OldCalibrationCamera.load method')
        c = CalibrationCamera.from_json(save_class)
        return c


class Calibration(object):
    """A class for calibrated rotation system

    The world 3D coordinates are natively expressed in a frame defined by the axis of rotation and a reference
    camera:
        - the axis of rotation, oriented toward the sky, is the world Z+;
        - the altitude of the reference camera is Z=0;
        - the rotation of the XY frame around the axis is given by `frame_convention`:
            - 'position' (default): the reference camera is at (0, -distance, 0), that is the horizontal plane
              containing the camera and the origin is the XY plane, Y+ pointing from the camera to origin. It is
              undefined for a camera positioned on the axis;
            - 'image': The X axis of the reference camera (along the width of its images, from left to right) defines X+:
               for a camera placed on the axis of rotation looking downwards, the bottom of its images is towards Y-.
    """

    FRAME_CONVENTIONS = ('position', 'image')
    # floating-point tolerances, not tuning parameters (lengths in the calibration units, angles in radians):
    # - the parameters of the reference camera fixed by the frame convention are zero up to the rounding of
    #   set_frame_convention (~1e-13), so a larger value means the camera does not follow the convention;
    _CONVENTION_TOLERANCE = 1e-6
    # - below this distance to the axis of rotation (or norm of a unit vector projected on the XY plane),
    #   the direction that set_frame_convention needs is undefined.
    _AXIS_TOLERANCE = 1e-9

    def __init__(self,angle_factor=1, targets=None, cameras=None, target_points=None,
                 reference_camera='side', clockwise_rotation=True, calibration_statistics=None, frames=None,
                 frame_convention='position'):
        if frame_convention not in self.FRAME_CONVENTIONS:
            raise ValueError(f'unknown frame_convention: {frame_convention}')
        self.frame_convention = frame_convention
        self.angle_factor = angle_factor
        self._targets = {}
        self._targets_points = {}
        self._cameras = {}
        if cameras is not None:
            self._cameras = deepcopy(cameras)
        if targets is not None:
            self._targets = deepcopy(targets)
        if target_points is not None:
            self._targets_points = target_points
        self.clockwise = clockwise_rotation
        self.reference_camera = reference_camera

        self.calibration_statistics = calibration_statistics
        if frames is not None:
            self.frames = frames
        else:
            self.frames = {}
        # {camera: report} of how well the images tell the layout of a camera (see layout.estimate_camera_layout)
        self.layout_quality = {}

    @property
    def _nb_targets(self):
        return len(self._targets)
    @property
    def _nb_cameras(self):
        return len(self._cameras)

    def __str__(self):
        out = 'Calibration:\n\n'

        out += 'Angle factor : ' + str(self.angle_factor) + '\n'
        out += 'Clockwise rotation : ' + str(self.clockwise) + '\n'
        out += 'Frame convention : ' + self.frame_convention + '\n\n'

        for id_camera, camera in self._cameras.items():
            out += 'Camera {}'.format(id_camera)
            if id_camera == self.reference_camera:
                out += ' (reference)'
            out += ': \n'
            out += str(camera)

        for id_target, target in self._targets.items():
            out += 'Target {}: \n'.format(id_target)
            out += str(target)

        return out

    def to_dict(self):
        """The calibration as a dict of JSON types (see dump and from_dict)"""
        save_class = dict()
        save_class['angle_factor'] = self.angle_factor
        save_class['clockwise'] = self.clockwise
        save_class['reference_camera'] = self.reference_camera
        if self.frame_convention != 'position':  # files of the position convention are unchanged
            save_class['frame_convention'] = self.frame_convention
        save_class['cameras_parameters'] = {id_camera: camera.to_json() for id_camera, camera in self._cameras.items()}
        save_class['targets_parameters'] = {id_target: t.to_json() for id_target, t in self._targets.items()}
        if self._targets_points:
            save_class['target_points'] = {k: numpy.asarray(v).tolist() for k, v in self._targets_points.items()}

        if self.calibration_statistics is not None:
            save_class['calibration_statistics'] = self.calibration_statistics
        if self.layout_quality:
            save_class['layout_quality'] = self.layout_quality

        if len(self.frames) > 0:
            save_class['frames'] = {id_frame: frame.to_json() for id_frame, frame in self.frames.items()}
        return save_class

    def dump(self, filename):
        with open(filename, 'w') as output_file:
            json.dump(self.to_dict(), output_file,
                      sort_keys=True,
                      indent=4,
                      separators=(',', ': '))

    @staticmethod
    def from_dict(save_class):
        c = Calibration()
        c._cameras = {id_camera: CalibrationCamera.from_json(pars)
                      for id_camera, pars in save_class['cameras_parameters'].items()}
        c._targets = {id_target: CalibrationFrame.from_json(pars)
                      for id_target, pars in save_class['targets_parameters'].items()}
        c.angle_factor = save_class['angle_factor']
        c.clockwise = save_class['clockwise']
        c.reference_camera = save_class['reference_camera']
        c.frame_convention = save_class.get('frame_convention', 'position')
        if 'calibration_statistics' in save_class:
            c.calibration_statistics = save_class['calibration_statistics']
        if 'frames' in save_class:
            c.frames = {id_frame: CalibrationFrame.from_json(pars)
                             for id_frame, pars in save_class['frames'].items()}
        if 'target_points' in save_class:
            c._targets_points = {k: numpy.array(v) for k, v in save_class['target_points'].items()}
        c.layout_quality = save_class.get('layout_quality', {})
        return c

    @staticmethod
    def load(filename):
        with open(filename, 'r') as input_file:
            save_class = json.load(input_file)
        return Calibration.from_dict(save_class)

    def rename_targets(self, names):
        """Rename targets

        Args:
            names: a {target: new name} dict. Targets not in it keep their name
        """
        new = {t: names.get(t, t) for t in self._targets}
        if len(set(new.values())) < len(new):
            raise ValueError(f"two targets would have the same name: {new}")
        self._targets = {new[t]: frame for t, frame in self._targets.items()}
        self._targets_points = {new.get(t, t): p for t, p in self._targets_points.items()}

    def set_frame_convention(self, convention):
        """Express the calibration in the native frame of another convention (see Calibration)

        The frame turns around the axis of rotation: cameras, targets and user-defined frames are moved
        accordingly, and the projections of the points of the turntable are unchanged.
        """
        if convention not in self.FRAME_CONVENTIONS:
            raise ValueError(f'unknown frame_convention: {convention}')
        camera = self._cameras[self.reference_camera].get_frame()
        if convention == 'position':
            x, y, _ = camera.origin()
            if numpy.hypot(x, y) < self._AXIS_TOLERANCE:
                raise ValueError('the reference camera is on the axis: use the image convention')
            angle = -numpy.pi / 2 - numpy.arctan2(y, x)  # brings the camera to Y-
        else:
            ux, uy, _ = camera.axis(0)
            if numpy.hypot(ux, uy) < self._AXIS_TOLERANCE:
                raise ValueError('the width of the images of the reference camera is along the axis')
            angle = -numpy.arctan2(uy, ux)  # brings the X axis of the camera in the XZ plane, towards X+
        c, s = numpy.cos(angle), numpy.sin(angle)
        # the current frame, seen from the new one: global_frame turns items by angle around Z
        turn = Frame([(c, s, 0), (-s, c, 0), (0, 0, 1)])
        for item in list(self._cameras.values()) + list(self._targets.values()) + list(self.frames.values()):
            item.set_frame(turn.global_frame(item.get_frame()))
        self.frame_convention = convention


    def get_frame(self, frame='native'):

        if frame == 'native':
            return Frame()
        elif frame in self.frames:
            return self.frames[frame].get_frame()
        else:
            warnings.warn('frame: ' + frame + ' not defined, falling back to native world frame')
            return Frame()


    @staticmethod
    def turntable_frame(rotation, angle_factor=1, clockwise=True):
        """ Frame attached to turntable. This correspond to a rotation of the world native frame.

        Args:
            rotation: the rotation consign of the turning table
            angle_factor: a float multiplier of rotation consign to obtain actual rotation angle
            clockwise: is turntable rotating clockwise ?

        Returns:
            a frame object
        """

        alpha = numpy.radians(rotation * angle_factor)
        if clockwise:
            alpha *= -1

        return Frame([(numpy.cos(alpha), numpy.sin(alpha), 0),
                      (-numpy.sin(alpha), numpy.cos(alpha), 0),
                      (0, 0, 1)])

    @staticmethod
    def turntable_points(points, rotations, angle_factor=1, clockwise=True):
        """Coordinates of points of the turntable after several rotations, in the world native frame

        Args:
            points: an array of points (n, 3), positioned in the world native frame for a null rotation
            rotations, angle_factor, clockwise: see turntable_frame

        Returns:
            an array of points (number of rotations, n, 3)
        """
        points = numpy.asarray(points)
        alpha = numpy.radians(numpy.asarray(rotations, dtype=float) * angle_factor)[:, None]
        if clockwise:
            alpha = -alpha
        c, s = numpy.cos(alpha), numpy.sin(alpha)
        x, y, z = points.T
        return numpy.stack([c * x - s * y, s * x + c * y, numpy.broadcast_to(z, (len(alpha), len(z)))], axis=-1)

    def get_turntable_frame(self, rotation):
        return self.turntable_frame(rotation, self.angle_factor, self.clockwise)


    def get_projection(self, id_camera, rotation, world_frame='native', depth=False):

        camera = self._cameras[id_camera]
        fr_table = self.get_turntable_frame(rotation)
        fr_world = self.get_frame(world_frame)

        camera_proj = camera.get_projection(depth=depth)

        def projection(pts):
            # from world to native calibration points
            npts = fr_world.global_point(pts)
            # rotated pts
            rotated = fr_table.global_point(npts)
            return camera_proj(rotated)

        return projection

    def get_image_shape(self, id_camera):
        return self._cameras[id_camera].image_shape()

    def is_placed(self, id_camera):
        """Is the position of a camera known? (not for a camera with a single image: see
        layout.estimate_camera_layout)"""
        return self._cameras[id_camera].placed

    def world_frame(self, camera):
        """World frame defined by an alternative camera positioned in the current reference camera world frame"""
        ref_azim = -numpy.pi / 2 # by definition of the reference camera
        azim = numpy.arctan2(camera._pos_y, camera._pos_x)
        return CalibrationFrame.from_tuple((0, 0, camera._pos_z, 0, 0, azim - ref_azim))

    def frame_lines(self, view, angle, frame='native', l=100, w=10, at = (0, 0, 0)):
        base_axis = numpy.array(((1, 0, 0), (0, 1, 0), (0, 0, 1)))
        p = self.get_projection(view, angle, frame)
        origin = tuple(numpy.array(p(at)).astype(int).ravel())
        lines = []
        for axe in base_axis:
            end = tuple(numpy.array(p(numpy.array(at) + l * axe)).astype(int).ravel())
            col = tuple([int(x) for x in axe * 255])
            lines.append((origin, end, col, w))
        return lines

    #TODO : target_points should be managed by calibrator (just like image_points), not calibration
    def target_box(self, id_target, border=2):
        pts = self._targets_points[id_target]
        x, y, _ = zip(*pts)
        dx = numpy.min(numpy.abs(numpy.diff(x)))
        dy = numpy.max(numpy.abs(numpy.diff(y)))
        xmin, ymin, xmax, ymax = (numpy.min(x) - border * dx,
                                  numpy.min(y) - border * dy,
                                  numpy.max(x) + border * dx,
                                  numpy.max(y) + border * dy)

        return [numpy.array((xmin, ymin, 0)),
                numpy.array((xmin, ymax, 0)),
                numpy.array((xmax, ymax, 0)),
                numpy.array((xmax, ymin, 0))]

    def get_target_points(self, id_target, box=False, border=2):
        if id_target == 'world':
            fr_target = self.get_frame('native')
        else:
            fr_target = self._targets[id_target].get_frame()
        if box:
            pts = self.target_box(id_target, border=border)
        else:
            pts = self._targets_points[id_target]
        return fr_target.global_point(pts)

    def get_target_projected(self, id_camera, id_target, rotation, box=False, border=2):
        proj = self.get_projection(id_camera, rotation)
        target_pts = self.get_target_points(id_target, box=box, border=border)

        return proj(target_pts)

    def target_mask(self, id_camera, id_target, rotation, border=2):
        """Get image coordinate of a mask arround the target

            Args:
                border : the size of the border (in square_size units)
        """
        pts = self.get_target_projected(id_camera, id_target, rotation, box=True, border=border)
        u, v = zip(*pts)
        h, w = self._cameras[id_camera].image_shape()
        uc, vc = (numpy.clip(u, 1, w).astype(int),
                  numpy.clip(v, 1, h).astype(int))
        return list(zip(uc, vc))


class OldCalibrationCamera(object):
    """A class for using camera calibrated with older version of phenomenal (< 1.7.1)"""
    def __init__(self):
        # Camera Parameters
        self._cam_width_image = None
        self._cam_height_image = None
        self._cam_focal_length_x = None
        self._cam_focal_length_y = None
        self._cam_pos_x = None
        self._cam_pos_y = None
        self._cam_pos_z = None
        self._cam_rot_x = None
        self._cam_rot_y = None
        self._cam_rot_z = None
        self._angle_factor = None
        self._cam_origin_axis = None

    def __str__(self):
        out = ''
        out += 'Camera Parameters : \n'
        out += '\tFocal length X : ' + str(self._cam_focal_length_x) + '\n'
        out += '\tFocal length Y : ' + str(self._cam_focal_length_y) + '\n'
        out += '\tOptical Center X : ' + str(self._cam_width_image / 2.0) + '\n'
        out += '\tOptical Center Y : ' + str(self._cam_height_image / 2.0)
        out += '\n\n'

        out += '\tPosition X : ' + str(self._cam_pos_x) + '\n'
        out += '\tPosition Y : ' + str(self._cam_pos_y) + '\n'
        out += '\tPosition Z : ' + str(self._cam_pos_z) + '\n\n'

        out += '\tRotation X : ' + str(self._cam_rot_x) + '\n'
        out += '\tRotation Y : ' + str(self._cam_rot_y) + '\n'
        out += '\tRotation Z : ' + str(self._cam_rot_z) + '\n'

        out += '\t Angle Factor : ' + str(self._angle_factor) + '\n'

        out += '\tOrigin rotation position : \n'
        out += str(self._cam_origin_axis) + '\n\n'

        return out

    @staticmethod
    def pixel_coordinates(point_3d,
                          width_image, height_image,
                          focal_length_x, focal_length_y, depth=False):
        """ Compute image coordinates of a 3d point

        Args:
         - point (float, float, float): a point in space
                    expressed in camera frame coordinates

        return:
         - (int, int): coordinate of point in image in pix
        """
        pt = numpy.array(point_3d)
        x, y, z = pt.T

        u = x / z * focal_length_x + width_image / 2.0
        v = y / z * focal_length_y + height_image / 2.0
        d = -z

        if depth:
            if len(pt.shape) > 1:
                return numpy.column_stack((u, v, d))
            else:
                return u, v, d
        else:
            if len(pt.shape) > 1:
                return numpy.column_stack((u, v))
            else:
                return u, v


    @staticmethod
    def pixel_coordinates_2(point_3d, cx, cy, fx, fy):
        """ Compute image coordinates of a 3d point

        Args:
         - point (float, float, float): a point in space
                    expressed in camera frame coordinates

        return:
         - (int, int): coordinate of point in image in pix
        """
        # if point[2] < 1:
        #     raise UserWarning("point too close to the camera")

        u = point_3d[0] / point_3d[2] * fx + cx
        v = point_3d[1] / point_3d[2] * fy + cy

        return u, v

    @staticmethod
    def target_frame(pos_x, pos_y, pos_z,
                     rot_x, rot_y, rot_z,
                     alpha):

        origin = [
            pos_x * math.cos(alpha) - pos_y * math.sin(alpha),
            pos_x * math.sin(alpha) + pos_y * math.cos(alpha),
            pos_z]

        mat_rot_x = rotation_matrix(rot_x, x_axis)
        mat_rot_y = rotation_matrix(rot_y, y_axis)
        mat_rot_z = rotation_matrix(alpha + rot_z, z_axis)

        rot = concatenate_matrices(mat_rot_z, mat_rot_x, mat_rot_y)

        return Frame(rot[:3, :3].T, origin)

    @staticmethod
    def camera_frame(pos_x, pos_y, pos_z,
                     rot_x, rot_y, rot_z,
                     origin_axis):

        origin = (pos_x, pos_y, pos_z)

        mat_rot_x = rotation_matrix(rot_x, x_axis)
        mat_rot_y = rotation_matrix(rot_y, y_axis)
        mat_rot_z = rotation_matrix(rot_z, z_axis)

        rot = concatenate_matrices(origin_axis,
                                   mat_rot_x, mat_rot_y, mat_rot_z)

        return Frame(rot[:3, :3].T, origin)

    def get_camera_frame(self):
        return self.camera_frame(
            self._cam_pos_x, self._cam_pos_y, self._cam_pos_z,
            self._cam_rot_x, self._cam_rot_y, self._cam_rot_z,
            self._cam_origin_axis)

    def get_pixel_coordinates(self):
        def pixel_coords(pts):
            return self.pixel_coordinates(pts, self._cam_width_image, self._cam_height_image,
                                          self._cam_focal_length_x, self._cam_focal_length_y)
        return pixel_coords

    def get_projection(self, alpha, depth=False):

        fr_cam = self.get_camera_frame()

        angle = math.radians(alpha * self._angle_factor)

        def projection(pts):
            x, y, z = numpy.array(pts).T
            x, y = (- x * math.cos(angle) - y * math.sin(angle),
                    - x * math.sin(angle) + y * math.cos(angle))

            origin = numpy.column_stack((x, y, z))

            return self.pixel_coordinates(fr_cam.local_point(origin),
                                          self._cam_width_image,
                                          self._cam_height_image,
                                          self._cam_focal_length_x,
                                          self._cam_focal_length_y,
                                          depth=depth)

        return projection

    def get_projection2(self, alpha):
        fr_cam = self.camera_frame(
            self._cam_pos_x, self._cam_pos_y, self._cam_pos_z,
            self._cam_rot_x, self._cam_rot_y, self._cam_rot_z,
            self._cam_origin_axis)

        angle = math.radians(alpha * self._angle_factor)

        def projection(pt):
            # -pt[0] = x <=> For inverse X axis orientation
            origin = [pt[0] * math.cos(angle) - pt[1] * math.sin(angle),
                      pt[0] * math.sin(angle) + pt[1] * math.cos(angle),
                      pt[2]]

            return self.pixel_coordinates(fr_cam.local_point(origin),
                                          self._cam_width_image,
                                          self._cam_height_image,
                                          self._cam_focal_length_x,
                                          self._cam_focal_length_y)

        return projection

    @staticmethod
    def load(filename):
        with open(filename, 'r') as input_file:
            save_class = json.load(input_file)

        c = OldCalibrationCamera()
        c._cam_width_image = save_class['cam_width_image']
        c._cam_height_image = save_class['cam_height_image']
        c._cam_focal_length_x = save_class['cam_focal_length_x']
        c._cam_focal_length_y = save_class['cam_focal_length_y']
        c._cam_pos_x = save_class['cam_pos_x']
        c._cam_pos_y = save_class['cam_pos_y']
        c._cam_pos_z = save_class['cam_pos_z']
        c._cam_rot_x = save_class['cam_rot_x']
        c._cam_rot_y = save_class['cam_rot_y']
        c._cam_rot_z = save_class['cam_rot_z']
        c._angle_factor = save_class['angle_factor']
        c._cam_origin_axis = numpy.array(
            save_class['cam_origin_axis']).reshape((4, 4)).astype(
            numpy.float32)
        if 'target_1_pos_x' in save_class:
            c._target_1_pos_x = save_class['target_1_pos_x']
            c._target_1_pos_y = save_class['target_1_pos_y']
            c._target_1_pos_z = save_class['target_1_pos_z']
            c._target_1_rot_x = save_class['target_1_rot_x']
            c._target_1_rot_y = save_class['target_1_rot_y']
            c._target_1_rot_z = save_class['target_1_rot_z']
        if 'target_2_pos_x' in save_class:
            c._target_2_pos_x = save_class['target_2_pos_x']
            c._target_2_pos_y = save_class['target_2_pos_y']
            c._target_2_pos_z = save_class['target_2_pos_z']
            c._target_2_rot_x = save_class['target_2_rot_x']
            c._target_2_rot_y = save_class['target_2_rot_y']
            c._target_2_rot_z = save_class['target_2_rot_z']

        return c



# reader for old calibration
def normalise_angle(angle):
    """normalise an angle to the [-pi, pi] range"""
    angle = numpy.array(float(angle))
    modulo = 2 * numpy.pi
    angle %= modulo
    # force to [0, modulo] range
    angle = (angle + modulo) % modulo
    return angle - numpy.where(angle > modulo / 2., modulo, 0)


class OldCalibration(object):
    """A class for loading, inspecting and convert old Calibration to new Calibration"""

    def __init__(self, cameras, targets=None):
        """ Instantiate an OldCalibration instance

        Args:
            cameras: a {id_camera: OldCalibrationCamera, ...} dict of calibrated cameras objects (see
            OldCameraCalibration class)
            chessboards: a {id_target: Chessboard, ...} dict of Chessboard objects (see Chessboard class in
            chessboard.py)
        """
        self.cameras = cameras
        self.targets = targets

    @staticmethod
    def load(camera_calibration_paths):
        cameras = {}
        for id_camera, cam_path in camera_calibration_paths.items():
            cameras[id_camera] = OldCalibrationCamera.load(cam_path)
        return OldCalibration(cameras)

    def get_projection(self, id_camera, angle, depth=False):
        return self.cameras[id_camera].get_projection(angle, depth=depth)

    def calibration_error(self):
        """error (pixels) between detected target image points and reprojection of 3D target points"""

        assert self.targets is not None
        image_points = {camera: {k: v.get_corners_2d(camera) for k, v in self.targets.items()} for camera in
                        self.cameras}
        target_points = {k: v.get_corners_local_3d(old_style=True) for k, v in self.targets.items()}

        err = 0
        nb_pts = 0
        target_parameters = vars(self.cameras['side'])
        for camera in image_points:
            for target in image_points[camera]:
                for angle in image_points[camera][target]:
                    cam = self.cameras[camera]
                    pars = [target_parameters['_' + target + '_' + x] for x in ('pos_x', 'pos_y', 'pos_z',
                                                                                'rot_x', 'rot_y', 'rot_z')]
                    pars += [numpy.radians(cam._angle_factor * angle)]
                    fr_target = cam.target_frame(*pars)
                    fr_cam = cam.get_camera_frame()
                    pix_coord = cam.get_pixel_coordinates()
                    pts_ref = image_points[camera][target][angle]
                    pts = pix_coord(fr_cam.local_point(fr_target.global_point(target_points[target])))
                    nb_pts += len(pts)
                    err += numpy.linalg.norm(pts - pts_ref, axis=1).sum()

        return err, float(err) / nb_pts

    def guess_new_calibration(self):
        """Instantiate a Calibration object using fitted parameters

        Returns:
            An (unfitted) Calibration object
        """
        cameras = {}
        targets = {}
        #
        angle_factor = self.cameras['side']._angle_factor
        tpars = vars(self.cameras['side'])
        for tn, target in self.targets.items():
            w, h = target.shape
            size = target.square_size
            chess_origin = ((w / 2.) * size, (h / 2.) * size)

            t = CalibrationFrame()
            t._pos_x = -tpars['_' + tn + '_pos_x'] - chess_origin[0]
            t._pos_y = tpars['_' + tn + '_pos_y'] - chess_origin[1]
            t._pos_z = tpars['_' + tn + '_pos_z']
            # change of definition for rot
            t._rot_x = normalise_angle(tpars['_' + tn + '_rot_x'] - tpars['_' + tn + '_rot_y'])
            t._rot_y = 0
            t._rot_z = - normalise_angle(tpars['_' + tn + '_rot_z'])
            targets[tn] = t

        for cn, camera in self.cameras.items():
            c = CalibrationCamera()
            c._width_image = camera._cam_width_image
            c._height_image = camera._cam_height_image
            c._focal_length_x = camera._cam_focal_length_x
            c._focal_length_y = camera._cam_focal_length_y
            c._pos_x = - camera._cam_pos_x
            c._pos_y = camera._cam_pos_y
            c._pos_z = camera._cam_pos_z
            if cn == 'side':
                # origin matrix for side cameras corresponds to -pi/2 rot around x axis
                rx = camera._cam_rot_x - numpy.pi / 2.
                ry = camera._cam_rot_y
                rz = camera._cam_rot_z
            else:
                rx = camera._cam_rot_x + numpy.pi
                ry = camera._cam_rot_y
                rz = camera._cam_rot_z + numpy.pi / 2.
            c._rot_x, c._rot_y, c._rot_z = normalise_angle(rx), normalise_angle(ry), normalise_angle(rz)
            cameras[cn] = c

        return Calibration(angle_factor=angle_factor, cameras=cameras, targets=targets,
                                 clockwise_rotation=True, reference_camera='side')


# ==============================================================================
# chessboards on a turntable (the functions that use them are in the module boards)


def _rotation_key(rotation):
    from .boards import _rotation_key

    return _rotation_key(rotation)


DIRECTIONS = {
    "top": (0, -1),
    "bottom": (0, 1),
    "left": (-1, 0),
    "right": (1, 0),
    "top-left": (-1, -1),
    "top-right": (1, -1),
    "bottom-left": (-1, 1),
    "bottom-right": (1, 1),
}
"""Directions on an image (u to the right, v downwards)"""

LEVELS = ("top", "middle", "bottom")


# ------------------------------------------------------------------------------
# objects


class Board:
    """A chessboard on the turntable, as the user declares it

    Parameters
    ----------
    name : str
        name of the chessboard, not a number (chessboards found but not named are numbered)
    shape : (int, int)
        number of corners along the width and the height of the chessboard
    square_size : float
        distance between two corners (world units, for example mm)
    seen, cardinal, level : dict, optional
        hints that tell which chessboard is which on the images of a camera, if several have the
        same shape (see the module `boards`)
    """

    def __init__(self, name, shape, square_size, seen=None, cardinal=None, level=None):
        self.name = str(name)
        if self.name.lstrip("-").isdigit():
            raise ValueError(f"the name of a chessboard is not a number: {name}")
        self.shape = tuple(int(x) for x in shape)
        self.square_size = float(square_size)
        self.seen = {c: _rotation_key(r) for c, r in (seen or {}).items()}
        self.cardinal = {}
        for camera, value in (cardinal or {}).items():
            direction, rotation = (value, 0) if isinstance(value, str) else value
            if direction not in DIRECTIONS:
                raise ValueError(f"unknown direction {direction!r}, not in {list(DIRECTIONS)}")
            self.cardinal[camera] = (direction, _rotation_key(rotation))
        self.level = {}
        for camera, value in (level or {}).items():
            if not isinstance(value, (int, numpy.integer)) and value not in LEVELS:
                raise ValueError(f"unknown level {value!r}: {LEVELS} or a rank")
            self.level[camera] = value if isinstance(value, str) else int(value)

    @property
    def points(self):
        """Corners in the frame of the chessboard (see `boards.board_points`)"""
        from .boards import board_points

        return board_points(self.square_size, self.shape)

    @property
    def model(self):
        """(shape, square_size): chessboards of the same model look the same"""
        return self.shape, self.square_size

    def to_json(self):
        saved = {"name": self.name, "shape": list(self.shape), "square_size": self.square_size}
        for hint in ("seen", "cardinal", "level"):
            values = getattr(self, hint)
            if values:
                saved[hint] = {c: list(v) if isinstance(v, tuple) else v for c, v in values.items()}
        return saved

    @staticmethod
    def from_json(saved):
        return Board(**saved)

    def __repr__(self):
        hints = "".join(f", {h}={getattr(self, h)}" for h in ("seen", "cardinal", "level") if getattr(self, h))
        return f"Board({self.name!r}, {self.shape}, {self.square_size:g}{hints})"


class BoardTracks:
    """Chessboards found on the images of cameras, linked from one image to the next

    It is the output of `boards.track_boards`, and the input of the
    calibration. `display.show_tracks` draw it.

    Parameters
    ----------
    boards : list of Board
        the chessboards declared
    """

    def __init__(self, boards):
        self.boards = {}
        for board in boards:
            if board.name in self.boards:
                raise ValueError(f"two chessboards are named {board.name}")
            self.boards[board.name] = board
        self._cameras = {}

    def add_camera(self, camera, image_size, focal_length, tracks, boards=None):
        """Add the tracks of a camera

        Parameters
        ----------
        camera : str
            name of the camera
        image_size : (int, int)
            width and height of its images
        focal_length : float
            estimate of its focal length (pixels)
        tracks : list of dict
            [{rotation: corners}, ...], the corners (u, v) of the chessboards found after
            rotations (degrees) of the turntable, linked from one image to the next
        boards : list of list of str, optional
            for each track, the names of the chessboards it can be. By default, those with the
            number of corners of the track
        """
        tracks = [{_rotation_key(r): numpy.asarray(c, dtype=float).reshape(-1, 2) for r, c in t.items()} for t in tracks]
        if boards is None:
            boards = [
                [b.name for b in self.boards.values() if numpy.prod(b.shape) == len(next(iter(t.values())))]
                for t in tracks
            ]
        if len(boards) != len(tracks):
            raise ValueError("one list of chessboards per track is needed")
        self._cameras[camera] = {
            "image_size": tuple(int(s) for s in image_size),
            "focal_length": float(focal_length),
            "tracks": tracks,
            "boards": [list(b) for b in boards],
        }

    @property
    def cameras(self):
        """Names of the cameras"""
        return list(self._cameras)

    def image_size(self, camera):
        """(width, height) of the images of a camera"""
        return self._cameras[camera]["image_size"]

    def focal_length(self, camera):
        """Estimate of the focal length of a camera (pixels)"""
        return self._cameras[camera]["focal_length"]

    def tracks(self, camera):
        """[{rotation: corners}, ...]: the tracks of a camera, the order of their rotations being
        that of the track (it can go on through 0 degrees)"""
        return self._cameras[camera]["tracks"]

    def candidates(self, camera):
        """For each track of a camera, the names of the chessboards it can be"""
        return self._cameras[camera]["boards"]

    def names(self, camera):
        """For each track of a camera, the name of its chessboard, or None if it is not known"""
        return [b[0] if len(b) == 1 else None for b in self.candidates(camera)]

    def detections(self, camera):
        """{rotation: [corners, ...]}: the detections of a camera, image by image (see
        `boards.detections_from_tracks`)"""
        from .boards import detections_from_tracks

        return detections_from_tracks(self.tracks(camera))

    def owners(self, camera):
        """{rotation: [track, ...]}: the track of each detection of detections(camera)"""
        from .boards import _detections_and_tracks

        return _detections_and_tracks(self.tracks(camera))[1]

    def detection_names(self, camera):
        """{rotation: [name, ...]}: the name of the chessboard of each detection of detections(camera),
        or None if it is not known (see names)"""
        names = self.names(camera)
        return {r: [names[k] for k in tracks] for r, tracks in self.owners(camera).items()}

    def model(self):
        """(shape, square_size) of the chessboards, if they are all the same model"""
        models = {b.model for b in self.boards.values()}
        if len(models) != 1:
            raise NotImplementedError("the calibration needs chessboards of one model (shape and square size)")
        return models.pop()

    def to_json(self):
        return {
            "boards": [b.to_json() for b in self.boards.values()],
            "cameras": {
                camera: {
                    "image_size": list(content["image_size"]),
                    "focal_length": content["focal_length"],
                    # [rotation, corners] pairs: the order of the rotations along a track is kept
                    "tracks": [
                        {"boards": names, "views": [[r, c.tolist()] for r, c in t.items()]}
                        for t, names in zip(content["tracks"], content["boards"])
                    ],
                }
                for camera, content in self._cameras.items()
            },
        }

    @staticmethod
    def from_json(saved):
        tracks = BoardTracks([Board.from_json(b) for b in saved["boards"]])
        for camera, content in saved["cameras"].items():
            tracks.add_camera(
                camera,
                content["image_size"],
                content["focal_length"],
                [{r: c for r, c in t["views"]} for t in content["tracks"]],
                [t["boards"] for t in content["tracks"]],
            )
        return tracks

    def dump(self, filename):
        """Save in JSON"""
        with open(filename, "w") as output_file:
            json.dump(self.to_json(), output_file)

    @staticmethod
    def load(filename):
        """Read a file written by dump"""
        with open(filename) as input_file:
            return BoardTracks.from_json(json.load(input_file))

    def summary(self):
        """Text: for each camera, its tracks and what they are"""
        lines = []
        for camera in self.cameras:
            lines.append(f"{camera}: focal length {self.focal_length(camera):.0f} pixels, images {self.image_size(camera)}")
            for k, (t, names) in enumerate(zip(self.tracks(camera), self.candidates(camera))):
                rotations = list(t)
                what = names[0] if len(names) == 1 else "one of " + ", ".join(names) if names else "none declared"
                lines.append(f"  track {k}: {len(t)} images, {rotations[0]:g} to {rotations[-1]:g} degrees: {what}")
        return "\n".join(lines)

    def __repr__(self):
        return f"BoardTracks({list(self.boards.values())}, cameras {self.cameras})"
