"""2D affine geometry and PDF <-> visual coordinate transforms."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Matrix:
    """2D affine transform matrix [a, b, c, d, e, f] in PDF row-vector convention:
    x' = a*x + c*y + e
    y' = b*x + d*y + f
    """

    a: float = 1.0
    b: float = 0.0
    c: float = 0.0
    d: float = 1.0
    e: float = 0.0
    f: float = 0.0

    @classmethod
    def identity(cls) -> "Matrix":
        return cls()

    @classmethod
    def translate(cls, tx: float, ty: float) -> "Matrix":
        return cls(1.0, 0.0, 0.0, 1.0, tx, ty)

    @classmethod
    def scale(cls, sx: float, sy: float) -> "Matrix":
        return cls(sx, 0.0, 0.0, sy, 0.0, 0.0)

    def matmul(self, other: "Matrix") -> "Matrix":
        """Compose self * other in PDF row-vector order: apply self then other:
        Wait: in PDF CTM, [x' y' 1] = [x y 1] * M_local * M_ctm.
        Here `m1.matmul(m2)` computes M1 * M2 (row vector * M1 * M2).
        """
        return Matrix(
            a=self.a * other.a + self.b * other.c,
            b=self.a * other.b + self.b * other.d,
            c=self.c * other.a + self.d * other.c,
            d=self.c * other.b + self.d * other.d,
            e=self.e * other.a + self.f * other.c + other.e,
            f=self.e * other.b + self.f * other.d + other.f,
        )

    def transform_point(self, x: float, y: float) -> tuple[float, float]:
        return (self.a * x + self.c * y + self.e, self.b * x + self.d * y + self.f)

    def transform_bbox(self, bbox: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = bbox
        pts = [
            self.transform_point(x0, y0),
            self.transform_point(x1, y0),
            self.transform_point(x0, y1),
            self.transform_point(x1, y1),
        ]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return (min(xs), min(ys), max(xs), max(ys))

    def approx_scale(self) -> float:
        sx = math.hypot(self.a, self.b)
        sy = math.hypot(self.c, self.d)
        return (sx + sy) * 0.5


def visual_dimensions(crop_box: tuple[float, float, float, float], page_rotation: int) -> tuple[float, float]:
    """Return (visual_width, visual_height) after applying CropBox and Rotate."""
    w = abs(crop_box[2] - crop_box[0])
    h = abs(crop_box[3] - crop_box[1])
    rot = page_rotation % 360
    if rot in (90, 270):
        return (h, w)
    return (w, h)


def pdf_to_visual_point(
    x: float,
    y: float,
    crop_box: tuple[float, float, float, float],
    page_rotation: int,
) -> tuple[float, float]:
    """Convert PDF bottom-left user space point to visual top-left point (X right, Y down)."""
    cx0, cy0, cx1, cy1 = crop_box
    if cx0 > cx1:
        cx0, cx1 = cx1, cx0
    if cy0 > cy1:
        cy0, cy1 = cy1, cy0
    w = cx1 - cx0
    h = cy1 - cy0
    lx = x - cx0
    ly = y - cy0
    rot = page_rotation % 360
    if rot == 0:
        return (lx, h - ly)
    if rot == 90:
        return (ly, lx)
    if rot == 180:
        return (w - lx, ly)
    if rot == 270:
        return (h - ly, w - lx)
    return (lx, h - ly)


def visual_to_pdf_point(
    vx: float,
    vy: float,
    crop_box: tuple[float, float, float, float],
    page_rotation: int,
) -> tuple[float, float]:
    """Convert visual top-left point (X right, Y down) back to PDF user space."""
    cx0, cy0, cx1, cy1 = crop_box
    if cx0 > cx1:
        cx0, cx1 = cx1, cx0
    if cy0 > cy1:
        cy0, cy1 = cy1, cy0
    w = cx1 - cx0
    h = cy1 - cy0
    rot = page_rotation % 360
    if rot == 0:
        lx, ly = vx, h - vy
    elif rot == 90:
        lx, ly = vy, vx
    elif rot == 180:
        lx, ly = w - vx, vy
    elif rot == 270:
        lx, ly = w - vy, h - vx
    else:
        lx, ly = vx, h - vy
    return (cx0 + lx, cy0 + ly)


def pdf_to_visual_bbox(
    bbox: tuple[float, float, float, float],
    crop_box: tuple[float, float, float, float],
    page_rotation: int,
) -> tuple[float, float, float, float]:
    """Convert PDF user-space bbox [x0, y0, x1, y1] to visual [vx0, vy0, vx1, vy1]."""
    x0, y0, x1, y1 = bbox
    pts = [
        pdf_to_visual_point(x0, y0, crop_box, page_rotation),
        pdf_to_visual_point(x1, y0, crop_box, page_rotation),
        pdf_to_visual_point(x0, y1, crop_box, page_rotation),
        pdf_to_visual_point(x1, y1, crop_box, page_rotation),
    ]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def visual_to_pdf_text_matrix(
    vx: float,
    vy_baseline: float,
    crop_box: tuple[float, float, float, float],
    page_rotation: int,
    block_rotation_deg: float = 0.0,
) -> tuple[float, float, float, float, float, float]:
    """Compute PDF text matrix [a, b, c, d, e, f] for drawing upright visual text at (vx, vy_baseline).
    In visual coords, text advances +X and ascends -Y.
    """
    px, py = visual_to_pdf_point(vx, vy_baseline, crop_box, page_rotation)
    px_dx, py_dx = visual_to_pdf_point(vx + 1.0, vy_baseline, crop_box, page_rotation)
    px_dy, py_dy = visual_to_pdf_point(vx, vy_baseline - 1.0, crop_box, page_rotation)
    # Unit basis in PDF space: x_axis = (px_dx - px, py_dx - py), y_axis (ascender up) = (px_dy - px, py_dy - py)
    ax, ay = px_dx - px, py_dx - py
    cx, cy = px_dy - px, py_dy - py
    if abs(block_rotation_deg) > 1e-4:
        rad = math.radians(block_rotation_deg)
        cos_r, sin_r = math.cos(rad), math.sin(rad)
        # In visual coords, clockwise rotation by deg maps +X -> (cos_r, sin_r) in visual (+X, +Y)
        # Visual (+1, 0) rotated clockwise: dx_v = cos_r, dy_v = sin_r -> pdf vector = cos_r * x_axis - sin_r * y_axis
        # Visual (0, -1) (up) rotated clockwise: dx_v = sin_r, dy_v = -cos_r -> pdf vector = sin_r * x_axis + cos_r * y_axis
        nax = cos_r * ax - sin_r * cx
        nay = cos_r * ay - sin_r * cy
        ncx = sin_r * ax + cos_r * cx
        ncy = sin_r * ay + cos_r * cy
        return (nax, nay, ncx, ncy, px, py)
    return (ax, ay, cx, cy, px, py)


def bbox_iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max(0.0, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(0.0, (b[2] - b[0]) * (b[3] - b[1]))
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def bbox_ioa(inner: tuple[float, float, float, float], outer: tuple[float, float, float, float]) -> float:
    """Intersection over area of `inner`."""
    ix0, iy0 = max(inner[0], outer[0]), max(inner[1], outer[1])
    ix1, iy1 = min(inner[2], outer[2]), min(inner[3], outer[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area = max(0.0, (inner[2] - inner[0]) * (inner[3] - inner[1]))
    return inter / area if area > 0 else 0.0
