"""
3-D tactile surface widget.

Uses pyqtgraph.opengl (OpenGL / GPU-backed) to render a single sensor's
data as either a scatter point cloud or a smooth interpolated surface,
with optional displacement-vector and force-vector quiver overlays.

Works for both live mode (push new TactileFrame) and playback.
"""

import numpy as np
import pyqtgraph.opengl as gl
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QCheckBox, QComboBox, QLabel, QSizePolicy
from PySide6.QtCore import Qt

try:
    from scipy.interpolate import griddata as _griddata
    _HAVE_SCIPY = True
except ImportError:
    _HAVE_SCIPY = False

from ...config import (
    GRID_SIZE, N_MARKERS, DISP_ARROW_SCALE, FORCE_ARROW_SCALE,
    DISP_NOISE_FLOOR, FORCE_NOISE_FLOOR,
)
from ...core.data_manager import TactileFrame


def _colormap_force_magnitude(forces: np.ndarray) -> np.ndarray:
    """Map per-point force magnitude to RGBA colours (blue→red)."""
    mag = np.linalg.norm(forces, axis=1)
    if mag.max() > 1e-9:
        t = (mag / mag.max()).clip(0, 1)
    else:
        t = np.zeros(len(mag))
    r = t
    g = np.zeros_like(t)
    b = 1.0 - t
    a = np.ones_like(t)
    return np.column_stack([r, g, b, a]).astype(np.float32)


def _auto_scale_factor(vectors: np.ndarray, base_scale: float, min_peak_len: float) -> float:
    """Boost tiny vectors so the strongest arrow remains visible on screen."""
    max_mag = float(np.linalg.norm(vectors, axis=1).max(initial=0.0))
    if max_mag <= 1e-9:
        return base_scale
    peak_len = max_mag * base_scale
    if peak_len >= min_peak_len:
        return base_scale
    return min_peak_len / max_mag


def _arrow_colors_by_magnitude(
    vectors: np.ndarray,
    light_rgb: tuple[float, float, float],
    dark_rgb: tuple[float, float, float],
    alpha_min: float,
    alpha_max: float,
) -> np.ndarray:
    """Create per-marker RGBA colors where stronger vectors look darker and less transparent."""
    mag = np.linalg.norm(vectors, axis=1)
    if mag.max() > 1e-9:
        t = (mag / mag.max()).clip(0, 1).astype(np.float32)
    else:
        t = np.zeros(len(mag), dtype=np.float32)

    light = np.array(light_rgb, dtype=np.float32)
    dark = np.array(dark_rgb, dtype=np.float32)
    rgb = light + (dark - light) * t[:, None]
    alpha = alpha_min + (alpha_max - alpha_min) * np.power(t, 0.8)
    return np.column_stack([rgb, alpha]).astype(np.float32)


def _build_quiver_3d(origins: np.ndarray, vectors: np.ndarray, scale: float,
                     colors_per_arrow):
    """
    Build 3-D quiver arrows for all markers.

    Each arrow contains a shaft plus two head wings, so negative-Z vectors
    visibly point downward rather than being flattened onto the XY plane.
    Returns (N*6, 3) segment array and matching (N*6, 4) float32 colours.
    """
    vecs = np.ascontiguousarray(vectors, dtype=np.float32)
    starts = np.ascontiguousarray(origins, dtype=np.float32)
    ends = starts + vecs * scale

    n = len(starts)
    lines = np.empty((n * 6, 3), dtype=np.float32)
    if isinstance(colors_per_arrow, tuple):
        colors = np.tile(np.array(colors_per_arrow, dtype=np.float32), (n * 6, 1))
    else:
        per_arrow = np.ascontiguousarray(colors_per_arrow, dtype=np.float32)
        colors = np.empty((n * 6, 4), dtype=np.float32)
        colors[0::6] = per_arrow
        colors[1::6] = per_arrow
        colors[2::6] = per_arrow
        colors[3::6] = per_arrow
        colors[4::6] = per_arrow
        colors[5::6] = per_arrow

    lines[0::6] = starts
    lines[1::6] = ends

    lengths = np.linalg.norm(vecs, axis=1)
    safe_lengths = np.where(lengths > 1e-9, lengths, 1.0).astype(np.float32)
    dirs = vecs / safe_lengths[:, None]

    refs = np.tile(np.array([0.0, 0.0, 1.0], dtype=np.float32), (n, 1))
    parallel = np.abs(dirs[:, 2]) > 0.9
    refs[parallel] = np.array([1.0, 0.0, 0.0], dtype=np.float32)

    side = np.cross(dirs, refs)
    side_norm = np.linalg.norm(side, axis=1)
    safe_side_norm = np.where(side_norm > 1e-9, side_norm, 1.0).astype(np.float32)
    side = side / safe_side_norm[:, None]

    head_len = np.maximum(lengths * scale * 0.22, scale * 0.6).astype(np.float32)
    head_len = np.minimum(head_len, lengths * scale * 0.45)
    head_width = head_len * 0.45

    wing_a = ends - dirs * head_len[:, None] + side * head_width[:, None]
    wing_b = ends - dirs * head_len[:, None] - side * head_width[:, None]

    zero_mask = lengths <= 1e-9
    wing_a[zero_mask] = ends[zero_mask]
    wing_b[zero_mask] = ends[zero_mask]

    lines[2::6] = ends
    lines[3::6] = wing_a
    lines[4::6] = ends
    lines[5::6] = wing_b
    return lines, colors


class Tactile3DWidget(QWidget):
    """
    Self-contained OpenGL widget showing tactile data for one sensor.

    Public API
    ----------
    update_frame(frame: TactileFrame)  – push new data, re-renders immediately
    clear()                            – reset to zeros
    """

    def __init__(self, title: str = "", parent=None):
        super().__init__(parent)
        self._title = title
        self._frame: TactileFrame | None = None
        self._build_ui()
        self._init_gl_items()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(4)

        # Title label
        if self._title:
            lbl = QLabel(self._title)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet("font-weight: bold; font-size: 11pt;")
            layout.addWidget(lbl)

        # GL view
        self._gl_view = gl.GLViewWidget()
        self._gl_view.setMinimumSize(350, 320)
        self._gl_view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._gl_view.setCameraPosition(distance=60, elevation=30, azimuth=45)
        layout.addWidget(self._gl_view)

        # Controls row
        ctrl_row = QHBoxLayout()

        self._mode_combo = QComboBox()
        self._mode_combo.addItem("Points", "points")
        self._mode_combo.addItem("Surface", "surface")
        self._mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        ctrl_row.addWidget(QLabel("Mode:"))
        ctrl_row.addWidget(self._mode_combo)

        self._show_disp = QCheckBox("Disp. Arrows")
        self._show_disp.setChecked(True)
        self._show_disp.setToolTip("Show 3-D displacement arrows for all tactile markers.\nStronger deformation is darker and less transparent.")
        self._show_disp.stateChanged.connect(self._on_overlay_changed)
        ctrl_row.addWidget(self._show_disp)

        self._show_force = QCheckBox("Force Arrows")
        self._show_force.setChecked(False)
        self._show_force.setToolTip("Show 3-D force arrows for all tactile markers.\nStronger force is darker and less transparent.")
        self._show_force.stateChanged.connect(self._on_overlay_changed)
        ctrl_row.addWidget(self._show_force)

        ctrl_row.addStretch()
        layout.addLayout(ctrl_row)

        # # Axis legend (colour-coded text below the GL view)
        # axis_row = QHBoxLayout()
        # # axis_labels = [("X →", "#ff4444"), ("Y →", "#44ff44"), ("Z →", "#4488ff")]
        # axis_labels = [("X →", "#ff4444"), ("Y →", "#44ff44")]
        # for text, color in axis_labels:
        #     lbl = QLabel(text)
        #     lbl.setStyleSheet(f"color:{color}; font-weight:bold; font-size:9pt;")
        #     axis_row.addWidget(lbl)
        # axis_row.addStretch()
        # layout.addLayout(axis_row)

    # ------------------------------------------------------------------
    # GL item setup
    # ------------------------------------------------------------------

    def _init_gl_items(self):
        # Reference grid
        grid = gl.GLGridItem()
        grid.setSize(30, 30)
        grid.setSpacing(3, 3)
        self._gl_view.addItem(grid)

        # Coordinate axes – sized to be clearly visible
        ax = gl.GLAxisItem()
        ax.setSize(15, 15, 15)
        self._gl_view.addItem(ax)

        # Axis labels using GLTextItem (X=red, Y=green, Z=blue)
        try:
            lx = gl.GLTextItem(pos=(16, 0, 0), text="X", color=(255, 80, 80, 255))
            ly = gl.GLTextItem(pos=(0, 16, 0), text="Y", color=(80, 255, 80, 255))
            # lz = gl.GLTextItem(pos=(0, 0, 16), text="Z", color=(80, 150, 255, 255))
            for item in (lx, ly):
                self._gl_view.addItem(item)
        except Exception:
            pass  # GLTextItem not available in all pyqtgraph builds – axis colours still visible

        # Point cloud (main geometry)
        dummy_pts = np.zeros((N_MARKERS, 3), dtype=np.float32)
        dummy_colors = np.tile([0.3, 0.6, 1.0, 1.0], (N_MARKERS, 1)).astype(np.float32)
        self._scatter = gl.GLScatterPlotItem(
            pos=dummy_pts, color=dummy_colors, size=4.0, pxMode=True
        )
        self._gl_view.addItem(self._scatter)

        # Surface mesh (hidden by default; visible only in "surface" mode)
        self._surface = gl.GLSurfacePlotItem(
            shader="normalColor", smooth=True, computeNormals=True, glOptions="opaque"
        )
        self._surface.setVisible(False)
        self._gl_view.addItem(self._surface)

        # Displacement quiver – shaft + arrowhead for each marker
        self._disp_lines = gl.GLLinePlotItem(
            mode="lines", width=1.5,
            color=np.tile([0.0, 1.0, 0.5, 0.9], (N_MARKERS * 6, 1)).astype(np.float32)
        )
        self._gl_view.addItem(self._disp_lines)

        # Force quiver – shaft + arrowhead for each marker
        self._force_lines = gl.GLLinePlotItem(
            mode="lines", width=1.5,
            color=np.tile([1.0, 0.5, 0.0, 0.8], (N_MARKERS * 6, 1)).astype(np.float32)
        )
        self._force_lines.setVisible(False)
        self._gl_view.addItem(self._force_lines)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def update_frame(self, frame: TactileFrame) -> None:
        self._frame = frame
        self._render()

    def clear(self) -> None:
        self._frame = None
        dummy = np.zeros((N_MARKERS, 3), dtype=np.float32)
        self._scatter.setData(pos=dummy)
        self._disp_lines.setData(
            pos=np.zeros((N_MARKERS * 6, 3), dtype=np.float32)
        )
        self._force_lines.setData(
            pos=np.zeros((N_MARKERS * 6, 3), dtype=np.float32)
        )

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------

    def _render(self):
        if self._frame is None:
            return

        P = self._frame.positions.astype(np.float32)   # (400, 3)
        D = self._frame.displacements.astype(np.float32)
        F = self._frame.forces.astype(np.float32)

        mode = self._mode_combo.currentData()

        if mode == "points":
            self._scatter.setVisible(True)
            self._surface.setVisible(False)
            colors = _colormap_force_magnitude(F)
            self._scatter.setData(pos=P, color=colors, size=5.0)

        else:  # surface
            self._scatter.setVisible(False)
            self._surface.setVisible(True)
            self._render_surface(P, D)

        # Displacement vectors – full 3-D arrows for all markers.
        # Hide entirely when the peak magnitude is below the noise floor, so
        # sensor noise at rest is not auto-magnified into random arrows.
        disp_peak = float(np.linalg.norm(D, axis=1).max(initial=0.0))
        if self._show_disp.isChecked() and disp_peak >= DISP_NOISE_FLOOR:
            disp_scale = _auto_scale_factor(D, DISP_ARROW_SCALE, min_peak_len=3.0)
            disp_colors = _arrow_colors_by_magnitude(
                D,
                light_rgb=(0.55, 1.00, 0.92),
                dark_rgb=(0.00, 0.25, 0.20),
                alpha_min=0.08,
                alpha_max=0.95,
            )
            disp_segs, clr = _build_quiver_3d(
                P, D, disp_scale, disp_colors
            )
            self._disp_lines.setData(pos=disp_segs, color=clr)
            self._disp_lines.setVisible(True)
        else:
            self._disp_lines.setVisible(False)

        # Force vectors – full 3-D arrows for all markers (same noise-floor guard)
        force_peak = float(np.linalg.norm(F, axis=1).max(initial=0.0))
        if self._show_force.isChecked() and force_peak >= FORCE_NOISE_FLOOR:
            force_scale = _auto_scale_factor(F, FORCE_ARROW_SCALE, min_peak_len=4.0)
            force_colors = _arrow_colors_by_magnitude(
                F,
                light_rgb=(1.00, 0.82, 0.40),
                dark_rgb=(0.35, 0.00, 0.00),
                alpha_min=0.06,
                alpha_max=0.98,
            )
            force_segs, clr = _build_quiver_3d(
                P, F, force_scale, force_colors
            )
            self._force_lines.setData(pos=force_segs, color=clr)
            self._force_lines.setVisible(True)
        else:
            self._force_lines.setVisible(False)

    def _render_surface(self, P: np.ndarray, D: np.ndarray):
        """
        Build a regular grid surface from sensor marker positions.

        The edge distortion seen previously was caused by linear griddata
        extrapolating beyond the convex hull of the markers.  Fix:
          1. Use 'nearest' fill outside the hull (no made-up values).
          2. Shrink the interpolation grid slightly (95%) so every grid
             point falls inside the marker cloud.
          3. Colour by dz displacement (not raw z) for clearer contact vis.
        """
        x = P[:, 0]
        y = P[:, 1]
        z = P[:, 2]
        dz = D[:, 2]

        n_grid = GRID_SIZE
        x_min, x_max = x.min(), x.max()
        y_min, y_max = y.min(), y.max()

        if x_max - x_min < 1e-6:
            x_max = x_min + 1.0
        if y_max - y_min < 1e-6:
            y_max = y_min + 1.0

        # Shrink by 5% on each side so grid stays strictly inside marker cloud
        x_pad = (x_max - x_min) * 0.05
        y_pad = (y_max - y_min) * 0.05
        x_1d = np.linspace(x_min + x_pad, x_max - x_pad, n_grid, dtype=np.float32)
        y_1d = np.linspace(y_min + y_pad, y_max - y_pad, n_grid, dtype=np.float32)
        xi, yi = np.meshgrid(x_1d, y_1d, indexing='ij')  # (n_grid, n_grid)

        pts = np.column_stack([x, y])
        if _HAVE_SCIPY:
            # 'linear' inside hull, 'nearest' outside (no wild extrapolation)
            z_2d = _griddata(pts, z, (xi, yi), method='linear')
            nan_mask = np.isnan(z_2d)
            if nan_mask.any():
                z_fill = _griddata(pts, z, (xi, yi), method='nearest')
                z_2d[nan_mask] = z_fill[nan_mask]

            dz_2d = _griddata(pts, dz, (xi, yi), method='linear')
            nan_mask2 = np.isnan(dz_2d)
            if nan_mask2.any():
                dz_fill = _griddata(pts, dz, (xi, yi), method='nearest')
                dz_2d[nan_mask2] = dz_fill[nan_mask2]
        else:
            # Fallback: sort markers into grid by x then y
            idx = np.lexsort((y, x))
            total = n_grid * n_grid
            z_2d = np.resize(z[idx], total).reshape(n_grid, n_grid).astype(np.float32)
            dz_2d = np.resize(dz[idx], total).reshape(n_grid, n_grid).astype(np.float32)

        z_2d = np.ascontiguousarray(z_2d, dtype=np.float32)
        dz_2d = np.ascontiguousarray(dz_2d, dtype=np.float32)

        dz_range = dz_2d.max() - dz_2d.min()
        norm_dz = (dz_2d - dz_2d.min()) / (dz_range + 1e-9)
        colors_surf = np.empty((n_grid, n_grid, 4), dtype=np.float32)
        colors_surf[..., 0] = norm_dz
        colors_surf[..., 1] = 0.3
        colors_surf[..., 2] = 1.0 - norm_dz
        colors_surf[..., 3] = 1.0

        self._surface.setData(x=x_1d, y=y_1d, z=z_2d, colors=colors_surf)

    # ------------------------------------------------------------------
    # Control callbacks
    # ------------------------------------------------------------------

    def _on_mode_changed(self, _idx: int):
        self._render()

    def _on_overlay_changed(self, _state: int):
        if self._frame is not None:
            self._render()
        else:
            # No data yet – apply visibility directly so the checkbox is responsive
            self._disp_lines.setVisible(self._show_disp.isChecked())
            self._force_lines.setVisible(self._show_force.isChecked())
