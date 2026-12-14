"""Стандартная библиотека столярных и слесарных соединений и металлопроката.

Все построения идут строго через обёртки `datum.geom` (без прямого импорта
ядра manifold3d). Хелперы возвращают готовые `Solid` или пары тел с
гарантированной соосностью отверстий и зазорами под клей.
"""

from __future__ import annotations

import math
from typing import Iterable

from datum.geom import (
    Solid,
    bbox,
    box,
    cone_z,
    cyl_z,
    diff,
    intersect,
    move,
    prism_xy,
    prism_xz,
    prism_yz,
    rotate,
    split_by_plane,
    union,
)

__all__ = [
    "angle_profile",
    "tube_profile",
    "dado_groove",
    "rabbet",
    "half_lap",
    "mortise_and_tenon",
    "miter_cut",
    "fastener_holes",
]


def _positive(val: float, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val <= 0:
        raise ValueError(f"{name} должно быть положительным числом, получено {val!r}")
    return float(val)


def angle_profile(
    length: float,
    leg_a: float,
    leg_b: float | None = None,
    thickness: float = 2.0,
    *,
    axis: str = "X",
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> Solid:
    """Стандартный равнополочный или неравнополочный металлический уголок.

    Профиль строится в первом квадранте поперечного сечения: полка `leg_a` вдоль
    первой поперечной оси, `leg_b` (по умолчанию равна `leg_a`) вдоль второй,
    длина `length` вдоль `axis` (`"X"`, `"Y"` или `"Z"`).
    """
    L = _positive(length, "length")
    a = _positive(leg_a, "leg_a")
    b = _positive(leg_a if leg_b is None else leg_b, "leg_b")
    t = _positive(thickness, "thickness")
    if t >= min(a, b):
        raise ValueError(f"толщина уголка {t:g} должна быть меньше полок ({a:g}, {b:g})")

    pts = [(0.0, 0.0), (a, 0.0), (a, t), (t, t), (t, b), (0.0, b)]
    ax = axis.strip().upper()
    if ax == "X":
        solid = prism_yz(pts, 0.0, L)
    elif ax == "Y":
        solid = prism_xz(pts, 0.0, L)
    elif ax == "Z":
        solid = prism_xy(pts, 0.0, L)
    else:
        raise ValueError(f"axis должен быть X, Y или Z, получено {axis!r}")
    ox, oy, oz = origin
    return move(solid, dx=ox, dy=oy, dz=oz) if (ox or oy or oz) else solid


def tube_profile(
    length: float,
    w: float,
    h: float | None = None,
    wall: float = 2.0,
    *,
    axis: str = "X",
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> Solid:
    """Профильная труба прямоугольного или квадратного сечения."""
    L = _positive(length, "length")
    width = _positive(w, "w")
    height = _positive(w if h is None else h, "h")
    t = _positive(wall, "wall")
    if 2.0 * t >= min(width, height):
        raise ValueError(f"удвоенная толщина стенки {2 * t:g} >= сечения ({width:g}×{height:g})")

    ax = axis.strip().upper()
    if ax == "X":
        outer = box(0.0, L, 0.0, width, 0.0, height)
        inner = box(-1.0, L + 1.0, t, width - t, t, height - t)
    elif ax == "Y":
        outer = box(0.0, width, 0.0, L, 0.0, height)
        inner = box(t, width - t, -1.0, L + 1.0, t, height - t)
    elif ax == "Z":
        outer = box(0.0, width, 0.0, height, 0.0, L)
        inner = box(t, width - t, t, height - t, -1.0, L + 1.0)
    else:
        raise ValueError(f"axis должен быть X, Y или Z, получено {axis!r}")
    solid = diff(outer, [inner])
    ox, oy, oz = origin
    return move(solid, dx=ox, dy=oy, dz=oz) if (ox or oy or oz) else solid


def dado_groove(
    part: Solid,
    *,
    axis: str = "Y",
    center: float = 0.0,
    width: float = 12.0,
    depth: float = 6.0,
    face: str = "z_max",
    margin: float = 1.0,
) -> Solid:
    """Выбрать прямой сквозной паз (dado) под полку или перегородку.

    `axis` — ось, вдоль которой идёт паз (`"X"`, `"Y"` или `"Z"`);
    `center` — координата середины паза по поперечной оси;
    `face` — грань входа фрезы/пилы (`"x_min"`, `"x_max"`, `"y_min"`, `"y_max"`, `"z_min"`, `"z_max"`).
    """
    w = _positive(width, "width")
    d = _positive(depth, "depth")
    lo, hi = bbox(part)
    ax = axis.strip().upper()
    f = face.strip().lower()
    if ax not in ("X", "Y", "Z"):
        raise ValueError(f"axis должен быть X, Y или Z, получено {axis!r}")
    face_axis = {"x_min": 0, "x_max": 0, "y_min": 1, "y_max": 1, "z_min": 2, "z_max": 2}.get(f)
    if face_axis is None:
        raise ValueError(f"неизвестная грань face={face!r}")
    run_axis = {"X": 0, "Y": 1, "Z": 2}[ax]
    if run_axis == face_axis:
        raise ValueError(f"паз вдоль {ax} не может входить с грани {face}")
    cross_axis = 3 - run_axis - face_axis

    bounds = [[0.0, 0.0], [0.0, 0.0], [0.0, 0.0]]
    bounds[run_axis] = [lo[run_axis] - margin, hi[run_axis] + margin]
    bounds[cross_axis] = [center - w / 2.0, center + w / 2.0]
    if f.endswith("_max"):
        bounds[face_axis] = [hi[face_axis] - d, hi[face_axis] + margin]
    else:
        bounds[face_axis] = [lo[face_axis] - margin, lo[face_axis] + d]

    cutter = box(bounds[0][0], bounds[0][1], bounds[1][0], bounds[1][1], bounds[2][0], bounds[2][1])
    return diff(part, [cutter])


def rabbet(
    part: Solid,
    *,
    edge: str = "x_min",
    face: str = "z_max",
    width: float = 10.0,
    depth: float = 6.0,
    margin: float = 1.0,
) -> Solid:
    """Выбрать четверть (rabbet) вдоль ребра, образованного гранями `edge` и `face`."""
    w = _positive(width, "width")
    d = _positive(depth, "depth")
    lo, hi = bbox(part)
    e = edge.strip().lower()
    f = face.strip().lower()
    axis_of = {"x_min": 0, "x_max": 0, "y_min": 1, "y_max": 1, "z_min": 2, "z_max": 2}
    if e not in axis_of or f not in axis_of:
        raise ValueError(f"edge ({edge!r}) и face ({face!r}) должны быть из {sorted(axis_of)}")
    ea, fa = axis_of[e], axis_of[f]
    if ea == fa:
        raise ValueError(f"грани {edge!r} и {face!r} параллельны и не образуют ребро")
    run_axis = 3 - ea - fa

    bounds = [[0.0, 0.0], [0.0, 0.0], [0.0, 0.0]]
    bounds[run_axis] = [lo[run_axis] - margin, hi[run_axis] + margin]
    bounds[ea] = [hi[ea] - w, hi[ea] + margin] if e.endswith("_max") else [lo[ea] - margin, lo[ea] + w]
    bounds[fa] = [hi[fa] - d, hi[fa] + margin] if f.endswith("_max") else [lo[fa] - margin, lo[fa] + d]
    cutter = box(bounds[0][0], bounds[0][1], bounds[1][0], bounds[1][1], bounds[2][0], bounds[2][1])
    return diff(part, [cutter])


def half_lap(
    part_a: Solid,
    part_b: Solid,
    *,
    axis: str = "Z",
    clearance: float = 0.1,
) -> tuple[Solid, Solid]:
    """Соединение вполдерева: вырезает встречные полутолщины в зоне пересечения двух деталей."""
    if clearance < 0 or not math.isfinite(clearance):
        raise ValueError(f"clearance должен быть >= 0, получено {clearance!r}")
    overlap = intersect([part_a, part_b])
    lo, hi = bbox(overlap)
    if any(hi[i] - lo[i] <= 1e-6 for i in range(3)):
        raise ValueError("детали не пересекаются — невозможно построить соединение вполдерева")
    ax = {"X": 0, "Y": 1, "Z": 2}.get(axis.strip().upper())
    if ax is None:
        raise ValueError(f"axis должен быть X, Y или Z, получено {axis!r}")

    mid = 0.5 * (lo[ax] + hi[ax])
    c = float(clearance)
    # part_a сохраняет нижнюю половину (вырезаем верхнюю), part_b сохраняет верхнюю (вырезаем нижнюю).
    b_top = [[lo[i] - c, hi[i] + c] for i in range(3)]
    b_top[ax] = [mid - c * 0.5, hi[ax] + 1.0]
    b_bot = [[lo[i] - c, hi[i] + c] for i in range(3)]
    b_bot[ax] = [lo[ax] - 1.0, mid + c * 0.5]

    cut_a = box(b_top[0][0], b_top[0][1], b_top[1][0], b_top[1][1], b_top[2][0], b_top[2][1])
    cut_b = box(b_bot[0][0], b_bot[0][1], b_bot[1][0], b_bot[1][1], b_bot[2][0], b_bot[2][1])
    return diff(part_a, [cut_a]), diff(part_b, [cut_b])


def mortise_and_tenon(
    mortise_part: Solid,
    tenon_part: Solid,
    *,
    axis: str = "+X",
    tenon_length: float = 20.0,
    tenon_width: float | None = None,
    tenon_thickness: float | None = None,
    clearance: float = 0.15,
) -> tuple[Solid, Solid]:
    """Соединение шип-паз с настраиваемым зазором под клей (0.1–0.2 мм).

    Наращивает шип на торце `tenon_part` в направлении `axis` и вырезает
    ответный паз с зазором `clearance` в `mortise_part`.
    Возвращает `(mortise_part_cut, tenon_part_with_tenon)`.
    """
    L = _positive(tenon_length, "tenon_length")
    if clearance < 0 or not math.isfinite(clearance):
        raise ValueError(f"clearance должен быть >= 0, получено {clearance!r}")

    ax_str = axis.strip().upper()
    axis_map = {"+X": (0, 1), "-X": (0, -1), "+Y": (1, 1), "-Y": (1, -1), "+Z": (2, 1), "-Z": (2, -1)}
    if ax_str not in axis_map:
        raise ValueError(f"axis должен быть одним из {list(axis_map)}, получено {axis!r}")
    ax_idx, sign = axis_map[ax_str]
    other = [i for i in range(3) if i != ax_idx]

    lo, hi = bbox(tenon_part)
    ext = [hi[i] - lo[i] for i in range(3)]
    ctr = [0.5 * (lo[i] + hi[i]) for i in range(3)]

    w_dim = ext[other[0]] * 0.65 if tenon_width is None else _positive(tenon_width, "tenon_width")
    t_dim = ext[other[1]] * 0.40 if tenon_thickness is None else _positive(tenon_thickness, "tenon_thickness")

    # Шип слегка заходит внутрь tenon_part (на 1 мм), чтобы булево union дало чистое единое тело.
    tb = [[0.0, 0.0], [0.0, 0.0], [0.0, 0.0]]
    mb = [[0.0, 0.0], [0.0, 0.0], [0.0, 0.0]]
    if sign > 0:
        tb[ax_idx] = [hi[ax_idx] - 1.0, hi[ax_idx] + L]
        mb[ax_idx] = [hi[ax_idx] - 0.5, hi[ax_idx] + L + clearance]
    else:
        tb[ax_idx] = [lo[ax_idx] - L, lo[ax_idx] + 1.0]
        mb[ax_idx] = [lo[ax_idx] - L - clearance, lo[ax_idx] + 0.5]

    tb[other[0]] = [ctr[other[0]] - w_dim / 2.0, ctr[other[0]] + w_dim / 2.0]
    tb[other[1]] = [ctr[other[1]] - t_dim / 2.0, ctr[other[1]] + t_dim / 2.0]
    mb[other[0]] = [tb[other[0]][0] - clearance, tb[other[0]][1] + clearance]
    mb[other[1]] = [tb[other[1]][0] - clearance, tb[other[1]][1] + clearance]

    tenon = box(tb[0][0], tb[0][1], tb[1][0], tb[1][1], tb[2][0], tb[2][1])
    mortise = box(mb[0][0], mb[0][1], mb[1][0], mb[1][1], mb[2][0], mb[2][1])
    return diff(mortise_part, [mortise]), union([tenon_part, tenon])


def miter_cut(
    part: Solid,
    *,
    plane_point: tuple[float, float, float],
    plane_normal: tuple[float, float, float],
) -> Solid:
    """Срез на ус (45° или произвольный угол): оставляет полупространство по `-plane_normal`."""
    nx, ny, nz = (float(v) for v in plane_normal)
    norm = math.sqrt(nx * nx + ny * ny + nz * nz)
    if norm <= 1e-12:
        raise ValueError("plane_normal не может быть нулевым")
    n = (nx / norm, ny / norm, nz / norm)
    px, py, pz = (float(v) for v in plane_point)
    offset = n[0] * px + n[1] * py + n[2] * pz
    _above, below = split_by_plane(part, n, offset)
    return below


def _align_z_to_axis(solid: Solid, axis: tuple[float, float, float]) -> Solid:
    """Повернуть тело, построенное вдоль +Z (от z=0 до +L), чтобы +Z совпал с `axis`."""
    ax, ay, az = axis
    norm = math.sqrt(ax * ax + ay * ay + az * az)
    if norm <= 1e-12:
        raise ValueError("ось отверстия не может быть нулевой")
    ax, ay, az = ax / norm, ay / norm, az / norm
    if az > 1.0 - 1e-9:
        return solid
    if az < -1.0 + 1e-9:
        return rotate(solid, rx=180.0)
    # Ось поворота k = (0,0,1) x (ax,ay,az) = (-ay, ax, 0)
    # Через углы Эйлера: сначала поворот вокруг Y на theta = acos(az), затем вокруг Z на phi = atan2(ay, ax).
    theta = math.degrees(math.acos(max(-1.0, min(1.0, az))))
    phi = math.degrees(math.atan2(ay, ax))
    return rotate(rotate(solid, ry=theta), rz=phi)


def _axis_vec(axis: str | tuple[float, float, float]) -> tuple[float, float, float]:
    if isinstance(axis, str):
        m = {"+X": (1.0, 0.0, 0.0), "-X": (-1.0, 0.0, 0.0),
             "+Y": (0.0, 1.0, 0.0), "-Y": (0.0, -1.0, 0.0),
             "+Z": (0.0, 0.0, 1.0), "-Z": (0.0, 0.0, -1.0)}
        k = axis.strip().upper()
        if k not in m:
            raise ValueError(f"неизвестная ось {axis!r}")
        return m[k]
    vx, vy, vz = (float(v) for v in axis)
    n = math.sqrt(vx * vx + vy * vy + vz * vz)
    if n <= 1e-12:
        raise ValueError("нулевой вектор оси")
    return (vx / n, vy / n, vz / n)


def fastener_holes(
    part_through: Solid,
    part_into: Solid,
    positions: Iterable[tuple[float, float, float]],
    axis: str | tuple[float, float, float],
    clearance_d: float,
    *,
    pilot_d: float | None = None,
    pilot_depth: float | None = None,
    countersink_d: float | None = None,
    countersink_angle: float = 90.0,
    n: int = 24,
) -> tuple[Solid, Solid]:
    """Просверлить гарантированно соосные проходные отверстия (с зенковкой) и направляющие в базе.

    `positions` — координаты точек входа головок крепежа `[x, y, z]` в сборке;
    `axis` — направление вкручивания (например `"-Z"`).
    Возвращает `(part_through_drilled, part_into_drilled)`.
    """
    cd = _positive(clearance_d, "clearance_d")
    pd = _positive(pilot_d, "pilot_d") if pilot_d is not None else None
    csd = _positive(countersink_d, "countersink_d") if countersink_d is not None else None
    if csd is not None and csd <= cd:
        raise ValueError(f"диаметр зенковки countersink_d={csd:g} должен быть > clearance_d={cd:g}")
    if countersink_angle <= 10.0 or countersink_angle >= 170.0:
        raise ValueError(f"угол зенковки должен быть в (10°, 170°), получено {countersink_angle}")

    pts = [tuple(float(v) for v in p) for p in positions]
    if not pts:
        return part_through, part_into
    av = _axis_vec(axis)

    # Оцениваем ход сверла по габаритам обеих деталей.
    lo_t, hi_t = bbox(part_through)
    lo_i, hi_i = bbox(part_into)
    diag_t = math.sqrt(sum((hi_t[k] - lo_t[k]) ** 2 for k in range(3))) + 4.0
    diag_i = math.sqrt(sum((hi_i[k] - lo_i[k]) ** 2 for k in range(3)))

    through_cutters: list[Solid] = []
    pilot_cutters: list[Solid] = []

    for px, py, pz in pts:
        # Проходное отверстие: от -2 мм до +diag_t вдоль оси (вычитается только из part_through).
        hole = cyl_z(cd, -2.0, diag_t, n=n)
        if csd is not None:
            cs_h = 0.5 * (csd - cd) / math.tan(math.radians(countersink_angle / 2.0))
            cs_top = cone_z(csd, cd, 0.0, cs_h, n=n)
            cs_lead = cyl_z(csd, -2.0, 0.05, n=n)
            hole = union([hole, cs_top, cs_lead])
        hole = move(_align_z_to_axis(hole, av), dx=px, dy=py, dz=pz)
        through_cutters.append(hole)

        if pd is not None:
            # Направляющее отверстие в part_into: если pilot_depth задана, отсчитываем
            # её от границы входа в part_into; иначе сверлим на глубину до 80% толщины.
            # Сначала находим дистанцию от точки входа до part_into проекцией на axis.
            proj_t = [
                ((lo_t[k] if av[k] < 0 else hi_t[k]) - p_k) * av[k]
                for k, p_k in enumerate((px, py, pz))
            ]
            t1_est = max(0.0, sum(proj_t))
            depth = float(pilot_depth) if pilot_depth is not None else max(8.0, min(25.0, diag_i * 0.5))
            if depth <= 0 or not math.isfinite(depth):
                raise ValueError(f"pilot_depth должна быть > 0, получено {pilot_depth!r}")
            # Старт чуть раньше границы part_into, конец на t1_est + depth (вычитается только из part_into).
            pilot = cyl_z(pd, max(-1.0, t1_est - 2.0), t1_est + depth, n=n)
            pilot = move(_align_z_to_axis(pilot, av), dx=px, dy=py, dz=pz)
            pilot_cutters.append(pilot)

    out_through = diff(part_through, through_cutters)
    out_into = diff(part_into, pilot_cutters) if pilot_cutters else part_into
    return out_through, out_into
