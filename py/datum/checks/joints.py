"""Проверки соединений Уровня 1: шурупы, болты, шканты (Eurocode 5 / Йохансен) и клей.

Все свойства пород, клеев и стали метизов берутся из каталога `datum.doc.materials`
или передаются явными аргументами — скрытых констант материалов в формулах нет.
Геометрические толщины, глубина захода, расстояния до кромок и пятно клея
измеряются напрямую по 3D-телам (`datum.geom`).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from datum.checks.result import CheckResult
from datum.doc.connections import axis_vector
from datum.doc.materials import (
    ADHESIVE_CATALOG,
    FASTENER_STEEL_F_UK_MPA,
    WorkshopMaterial,
    k_mod_for_duration,
    resolve_workshop_material,
)
from datum.geom.measure import bbox, extents, ray_hit, section_moments, section_xy, section_xz, section_yz
from datum.geom.solid import Solid

__all__ = [
    "ContactPatch",
    "FastenerCapacity",
    "compute_fastener_k_ser",
    "compute_fastener_capacity",
    "find_contact_patch",
    "fastener_joint",
    "glue_joint",
    "resolve_grain_vector",
]


@dataclass(frozen=True)
class ContactPatch:
    """Геометрия плоского пятна контакта двух тел."""

    area_mm2: float
    centroid: tuple[float, float, float]
    normal: tuple[float, float, float]        # от `against` к `part`
    plane_axis: int                           # 0 (YZ), 1 (XZ), 2 (XY)
    plane_coord: float
    I_u: float
    I_v: float
    J_p: float
    u_extent: float
    v_extent: float
    polygon: Any = None                       # shapely Polygon / MultiPolygon в плоскости (u, v)


@dataclass(frozen=True)
class FastenerCapacity:
    """Расчётные несущие способности и податливость одного метиза (Eurocode 5)."""

    F_v_rk: float           # характеристическая несущая способность на срез, Н
    F_v_rd: float           # расчётная на срез с учётом k_mod, Н
    F_ax_rk: float          # вырыв резьбы (характеристическая), Н
    F_head_rk: float        # продавливание головки (характеристическая), Н
    F_ax_rd: float          # расчётная осевая несущая способность, Н
    K_ser: float            # модуль податливости соединения, Н/мм
    governing_shear_mode: str
    end_grain_angle_deg: float
    is_end_grain: bool


def _mk(id_: str, title: str, status: str, message: str, **kw) -> CheckResult:
    return CheckResult(id=id_, title=title, group="joints", status=status, message=message, **kw)


def _positive(val: float, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val <= 0:
        raise ValueError(f"{name} должно быть положительным конечным числом, получено {val!r}")
    return float(val)


def _vec3(val, name: str) -> np.ndarray:
    arr = np.asarray(val, dtype=float)
    if arr.shape != (3,) or not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} должен быть вектором из 3 конечных чисел, получено {val!r}")
    return arr


def _orthonormal_basis(axis: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Два единичных ортогональных вектора в плоскости, перпендикулярной `axis`."""
    a = axis / np.linalg.norm(axis)
    ref = np.array([1.0, 0.0, 0.0]) if abs(a[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
    u = np.cross(a, ref)
    u = u / np.linalg.norm(u)
    v = np.cross(a, u)
    return u, v


def resolve_grain_vector(solid: Solid, grain_dir: str = "auto") -> np.ndarray | None:
    """Направление волокон детали в координатах сборки (None для изотропного материала)."""
    gd = (grain_dir or "auto").strip()
    if gd.lower() == "none":
        return None
    if gd.lower() != "auto":
        return np.asarray(axis_vector(gd), dtype=float)
    ex = extents(solid)
    idx = int(np.argmax(ex))
    vec = np.zeros(3, dtype=float)
    vec[idx] = 1.0
    return vec


def _require_material(name: str, role: str) -> WorkshopMaterial:
    mat = resolve_workshop_material(name)
    if mat is None:
        raise ValueError(
            f"материал {role} {name!r} не найден в каталоге мастерской `WORKSHOP_CATALOG`"
        )
    return mat


def compute_fastener_k_ser(
    mat_part: WorkshopMaterial,
    mat_against: WorkshopMaterial,
    d_outer_mm: float,
    kind: str = "screw",
) -> float:
    """Модуль податливости соединения $K_{\\text{ser}}$ (Н/мм) по EN 1995-1-1 Таблица 7.1.

    Для дерево–дерево: $K_{\\text{ser}} = \\rho_m^{1.5} \\cdot d / 23$ (где $\\rho_m$ в кг/м³).
    Для сталь/алюминий–дерево значение удваивается (стальная накладка не мнётся).
    """
    d = _positive(d_outer_mm, "d_outer_mm")
    rho_1 = mat_part.density * 1000.0
    rho_2 = mat_against.density * 1000.0
    if mat_part.kind == "metal" and mat_against.kind == "metal":
        # Металл–металл: сдвиговая жёсткость масштабируется от приведённого модуля упругости E_L.
        e_eff = 2.0 * mat_part.E_L * mat_against.E_L / max(mat_part.E_L + mat_against.E_L, 1.0)
        return 0.06 * e_eff * d
    if mat_part.kind == "metal" or mat_against.kind == "metal":
        rho_wood = rho_2 if mat_part.kind == "metal" else rho_1
        base = (rho_wood ** 1.5) * d / 23.0
        return 2.0 * base
    rho_m = math.sqrt(rho_1 * rho_2)
    factor = 20.0 if kind == "dowel" else (23.0 if kind in ("screw", "bolt", "confirmate") else 30.0)
    return (rho_m ** 1.5) * d / factor


def _embedment_strength(mat: WorkshopMaterial, d: float, predrilled: bool, kind: str) -> float:
    """Прочность на смятие $f_{h,k}$ (МПа) по Eurocode 5 §8.2 / §8.5."""
    if mat.kind == "metal":
        return 2.5 * mat.f_m
    rho_k = mat.density * 1000.0 * 0.90  # характеристическая плотность (~0.90 от средней)
    if mat.kind == "sheet_wood":
        return 0.11 * (1.0 - 0.01 * d) * rho_k
    if predrilled or kind in ("bolt", "dowel", "confirmate"):
        return 0.082 * (1.0 - 0.01 * d) * rho_k
    return 0.082 * rho_k * (d ** -0.3)


def compute_fastener_capacity(
    *,
    mat_part: WorkshopMaterial,
    mat_against: WorkshopMaterial,
    d_outer_mm: float,
    d_root_mm: float | None,
    t1_mm: float,
    t_pen_mm: float,
    l_ef_mm: float,
    head_d_mm: float,
    kind: str = "screw",
    predrilled: bool = False,
    yield_moment_nmm: float | None = None,
    steel_f_uk_mpa: float | None = None,
    axis_vec: np.ndarray | None = None,
    grain_against_vec: np.ndarray | None = None,
    service_duration: str = "long_term",
) -> FastenerCapacity:
    """Расчёт несущей способности одного метиза: 6 мод Йохансена, вырыв резьбы и головка."""
    d = _positive(d_outer_mm, "d_outer_mm")
    d_eff = float(d_root_mm) if d_root_mm is not None else (0.65 * d if kind in ("screw", "confirmate") else d)
    t1 = max(1.0, float(t1_mm))
    t2 = max(1.0, float(t_pen_mm))
    l_ef = max(0.0, float(l_ef_mm))

    # Пластический момент изгиба стержня M_y,Rk (EN 1995-1-1 §8.7.1 / §8.5.1).
    if yield_moment_nmm is not None:
        my_rk = _positive(yield_moment_nmm, "yield_moment_nmm")
    else:
        f_uk = float(steel_f_uk_mpa) if steel_f_uk_mpa is not None else FASTENER_STEEL_F_UK_MPA.get(kind, 600.0)
        if kind == "dowel":
            # Деревянный шкант: изгиб по модулю сопротивления круглого сечения.
            my_rk = (math.pi * (d ** 3) / 16.0) * f_uk
        else:
            my_rk = 0.30 * f_uk * (d_eff ** 2.6)

    # Угол оси метиза к направлению волокон базовой детали.
    angle_deg = 90.0
    is_end_grain = False
    if (axis_vec is not None and grain_against_vec is not None
            and mat_against.kind == "wood"):
        cos_a = min(1.0, abs(float(np.dot(axis_vec, grain_against_vec))))
        angle_deg = math.degrees(math.acos(cos_a))
        is_end_grain = angle_deg < 25.0

    # Осевой вырыв резьбы F_ax,Rk (EN 1995-1-1 §8.7.2).
    if kind == "bolt":
        # Сквозной болт с гайкой: ограничен прочностью стержня на растяжение.
        f_uk = float(steel_f_uk_mpa) if steel_f_uk_mpa is not None else FASTENER_STEEL_F_UK_MPA["bolt"]
        f_ax_rk = 0.9 * (math.pi * (d_eff ** 2) / 4.0) * f_uk
    elif kind == "dowel":
        # Гладкий шкант без клея держит на вырыв слабо (трение).
        f_ax_rk = 0.25 * math.pi * d * t2 * max(0.3, mat_against.f_t90)
    elif mat_against.kind == "metal":
        f_ax_rk = 0.6 * math.pi * d * min(l_ef, t2) * mat_against.f_v
    else:
        rho_k2 = mat_against.density * 1000.0 * 0.90
        if l_ef > 0:
            # EN 1995-1-1:2008 Eq. 8.38–8.40a
            f_ax_k = 0.52 * (d ** -0.5) * (max(l_ef, 4.0) ** -0.1) * (rho_k2 ** 0.8)
            k_d = min(d / 8.0, 1.0)
            rad = math.radians(angle_deg)
            # Базовая поправка EC5 (1.2 cos²α + sin²α) + дополнительное снижение 2.5× при вкручивании в торец.
            ec5_angle = 1.0 / (math.sin(rad) ** 2 + 1.2 * math.cos(rad) ** 2)
            end_grain_factor = (math.sin(rad) ** 2 + 0.40 * math.cos(rad) ** 2) if is_end_grain else 1.0
            # Для хрупких плит (ДСП/МДФ) резьба держит слабее, чем в массиве той же плотности.
            board_factor = 0.55 if mat_against.code in ("CHIPBOARD_LDSP", "MDF") else (
                0.85 if mat_against.kind == "sheet_wood" else 1.0
            )
            f_ax_rk = f_ax_k * d * l_ef * k_d * ec5_angle * end_grain_factor * board_factor
        else:
            f_ax_rk = 0.0

    # Продавливание головки F_head,Rk (EN 1995-1-1 §8.7.2).
    if kind == "dowel" or head_d_mm <= d:
        f_head_rk = f_ax_rk
    elif mat_part.kind == "metal":
        f_head_rk = math.pi * head_d_mm * t1 * mat_part.f_v
    else:
        rho_k1 = mat_part.density * 1000.0 * 0.90
        f_head_k = 12.0 if mat_part.kind != "sheet_wood" else 14.0
        f_head_rk = f_head_k * (head_d_mm ** 2) * ((rho_k1 / 350.0) ** 0.8)

    # 6 мод поперечного среза по теории Йохансена (EN 1995-1-1 Eq. 8.6).
    fh1 = _embedment_strength(mat_part, d_eff, predrilled, kind)
    fh2 = _embedment_strength(mat_against, d_eff, predrilled, kind)
    beta = fh2 / max(fh1, 1e-6)
    rope_allowed = kind in ("screw", "bolt", "confirmate")
    rope_cap_ratio = 0.25 if kind in ("screw", "confirmate") else (0.15 if kind == "bolt" else 0.0)

    def _with_rope(johansen_val: float) -> float:
        if not rope_allowed:
            return johansen_val
        rope = min(min(f_ax_rk, f_head_rk) / 4.0, rope_cap_ratio * johansen_val)
        return johansen_val + rope

    mode_a = fh1 * t1 * d_eff
    mode_b = fh2 * t2 * d_eff
    rt = t2 / t1
    mode_c = (fh1 * t1 * d_eff / (1.0 + beta)) * (
        math.sqrt(beta + 2.0 * beta * beta * (1.0 + rt + rt * rt) + (beta ** 3) * rt * rt)
        - beta * (1.0 + rt)
    )
    mode_d_j = 1.05 * (fh1 * t1 * d_eff / (2.0 + beta)) * (
        math.sqrt(2.0 * beta * (1.0 + beta) + 4.0 * beta * (2.0 + beta) * my_rk / (fh1 * d_eff * t1 * t1))
        - beta
    )
    mode_e_j = 1.05 * (fh1 * t2 * d_eff / (1.0 + 2.0 * beta)) * (
        math.sqrt(2.0 * beta * beta * (1.0 + beta) + 4.0 * beta * (1.0 + 2.0 * beta) * my_rk / (fh1 * d_eff * t2 * t2))
        - beta
    )
    mode_f_j = 1.15 * math.sqrt(2.0 * beta / (1.0 + beta)) * math.sqrt(2.0 * my_rk * fh1 * d_eff)

    modes = {
        "смятие_детали_1": mode_a,
        "смятие_детали_2": mode_b,
        "косое_смятие": mode_c,
        "шарнир_в_детали_2": _with_rope(mode_d_j),
        "шарнир_в_детали_1": _with_rope(mode_e_j),
        "два_пластических_шарнира": _with_rope(mode_f_j),
    }
    gov_mode, f_v_rk = min(modes.items(), key=lambda kv: kv[1])

    # Расчётные сопротивления с учётом длительности нагрузки k_mod слабейшего материала.
    kmod = min(k_mod_for_duration(mat_part, service_duration),
               k_mod_for_duration(mat_against, service_duration))
    f_v_rd = kmod * f_v_rk
    f_ax_rd = kmod * min(f_ax_rk, f_head_rk)
    k_ser = compute_fastener_k_ser(mat_part, mat_against, d, kind=kind)

    return FastenerCapacity(
        F_v_rk=f_v_rk,
        F_v_rd=f_v_rd,
        F_ax_rk=f_ax_rk,
        F_head_rk=f_head_rk,
        F_ax_rd=f_ax_rd,
        K_ser=k_ser,
        governing_shear_mode=gov_mode,
        end_grain_angle_deg=angle_deg,
        is_end_grain=is_end_grain,
    )


def _measure_solid_span_along_ray(
    solid: Solid,
    origin: np.ndarray,
    direction: np.ndarray,
    d_outer: float,
    max_dist: float = 500.0,
) -> tuple[float, float] | None:
    """Измерить вход и выход луча сквозь `solid` (устойчиво к просверленным отверстиям!).

    Если центральный луч проходит сквозь проходное или направляющее отверстие,
    зондируем по кольцу 4 точек на радиусе `max(d_outer * 0.85, 3.0)` вокруг оси.
    Возвращает `(s_enter, s_exit)` вдоль `direction` от `origin`, или `None`.
    """
    d = direction / np.linalg.norm(direction)
    u, v = _orthonormal_basis(d)
    r_ring = max(d_outer * 0.85, 3.0)
    offsets = [
        np.zeros(3),
        u * r_ring,
        -u * r_ring,
        v * r_ring,
        -v * r_ring,
    ]
    spans: list[tuple[float, float]] = []
    for off in offsets:
        start = origin + off - d * 5.0
        h1 = ray_hit(solid, start, d, max_dist=max_dist)
        if h1 is None:
            continue
        s1 = float(np.dot(np.asarray(h1[1]) - origin, d))
        # Продолжаем луч изнутри тела к выходу.
        p_in = np.asarray(h1[1]) + d * 0.05
        h2 = ray_hit(solid, p_in, d, max_dist=max_dist)
        if h2 is None:
            continue
        s2 = float(np.dot(np.asarray(h2[1]) - origin, d))
        if s2 > s1 + 0.1:
            spans.append((s1, s2))
            if off is offsets[0]:
                # Центральный луч попал в сплошной материал — используем его, если толщина не обрезана фаской.
                pass
    if not spans:
        return None
    # Берём медианный вход и максимальный выход среди попавших лучей кольца (игнорирует локальную зенковку/дырку).
    s_enter = float(np.median([s[0] for s in spans]))
    s_exit = max(s[1] for s in spans)
    return (s_enter, s_exit)


def _segment_distance_3d(p0: np.ndarray, p1: np.ndarray, q0: np.ndarray, q1: np.ndarray) -> float:
    """Точное кратчайшее расстояние между двумя отрезками в 3D."""
    u = p1 - p0
    v = q1 - q0
    w = p0 - q0
    a = float(np.dot(u, u))
    b = float(np.dot(u, v))
    c = float(np.dot(v, v))
    d = float(np.dot(u, w))
    e = float(np.dot(v, w))
    D = a * c - b * b
    if D < 1e-12:
        sc = 0.0
        tc = (e / c) if c > 1e-12 else 0.0
    else:
        sc = (b * e - c * d) / D
        tc = (a * e - b * d) / D
    sc = max(0.0, min(1.0, sc))
    tc = max(0.0, min(1.0, tc))
    # Повторное уточнение на краях отрезка.
    if sc in (0.0, 1.0) and c > 1e-12:
        tc = max(0.0, min(1.0, float(np.dot(p0 + sc * u - q0, v)) / c))
    if tc in (0.0, 1.0) and a > 1e-12:
        sc = max(0.0, min(1.0, float(np.dot(q0 + tc * v - p0, u)) / a))
    diff = (p0 + sc * u) - (q0 + tc * v)
    return float(np.linalg.norm(diff))


def _edge_distances_at_point(
    solid: Solid,
    pt: np.ndarray,
    axis: np.ndarray,
    grain_vec: np.ndarray | None,
) -> tuple[float, float]:
    """Измерить минимальные расстояния от точки `pt` внутри `solid` до торца (вдоль волокон) и кромки."""
    u, v = _orthonormal_basis(axis)
    # Выравниваем u вдоль проекции волокон на плоскость стыка, если волокна известны.
    if grain_vec is not None:
        proj = grain_vec - float(np.dot(grain_vec, axis)) * axis
        n_proj = float(np.linalg.norm(proj))
        if n_proj > 0.2:
            u = proj / n_proj
            v = np.cross(axis, u)
            v = v / np.linalg.norm(v)

    lo, hi = bbox(solid)
    diag = math.sqrt(sum((hi[i] - lo[i]) ** 2 for i in range(3))) + 5.0

    def probe_dir(d_vec: np.ndarray) -> float:
        h = ray_hit(solid, pt, d_vec, max_dist=diag)
        if h is not None:
            return float(h[0])
        # Фолбэк по габаритному ящику вдоль оси, если точка попала в направляющее отверстие.
        ts = []
        for k in range(3):
            if abs(d_vec[k]) > 1e-9:
                bound = hi[k] if d_vec[k] > 0 else lo[k]
                t = (bound - pt[k]) / d_vec[k]
                if t >= 0:
                    ts.append(t)
        return min(ts) if ts else 0.0

    a_end = min(probe_dir(u), probe_dir(-u))
    a_edge = min(probe_dir(v), probe_dir(-v))
    return a_end, a_edge


def fastener_joint(
    *,
    part: Solid,
    against: Solid,
    positions: list[list[float]] | tuple[tuple[float, float, float], ...],
    axis: str | list[float],
    d_outer: float,
    length: float,
    material_part: str,
    material_against: str,
    kind: str = "screw",
    d_root: float | None = None,
    thread_length: float | None = None,
    head: str = "countersunk",
    head_d: float | None = None,
    pilot_d: float | None = None,
    yield_moment_nmm: float | None = None,
    steel_f_uk_mpa: float | None = None,
    force: list[float] | tuple[float, float, float] = (0.0, 0.0, 0.0),
    moment: list[float] | tuple[float, float, float] = (0.0, 0.0, 0.0),
    grain_part: str = "auto",
    grain_against: str = "auto",
    service_duration: str = "long_term",
    safety: float = 1.5,
    other_fasteners: list[dict] | None = None,
    name: str = "крепёж",
) -> list[CheckResult]:
    """Комплексная проверка винтового/нагельного соединения по Eurocode 5 и теории Йохансена.

    Проверяет сразу все виды отказа:
      1. Геометрию захода и невыход острия наружу (`poke_through`);
      2. Краевые/торцевые расстояния и риск раскалывания с учётом породы (`edge_distances`);
      3. Непересечение метизов между собой (`fastener_collision`);
      4. Прочность на срез (6 мод Йохансена), вырыв резьбы (с поправкой на торец),
         продавливание головки и совместное действие среза и отрыва (`strength`).
    """
    t0 = time.perf_counter()
    d = _positive(d_outer, "d_outer")
    L = _positive(length, "length")
    sf_req = _positive(safety, "safety")
    if not positions:
        raise ValueError("positions должен содержать хотя бы одну точку крепления [x, y, z]")
    pts = [np.asarray(p, dtype=float) for p in positions]
    if any(p.shape != (3,) or not np.all(np.isfinite(p)) for p in pts):
        raise ValueError("каждая позиция в positions должна состоять из 3 конечных чисел [x, y, z]")
    av = np.asarray(axis_vector(axis), dtype=float)
    f_vec = _vec3(force, "force")
    m_vec = _vec3(moment, "moment")

    mat1 = _require_material(material_part, "прижимаемой детали")
    mat2 = _require_material(material_against, "базовой детали")
    g2 = resolve_grain_vector(against, grain_against)

    hd = float(head_d) if head_d is not None else (0.0 if head == "none" else 2.0 * d)
    tl = float(thread_length) if thread_length is not None else (0.7 * L if kind == "screw" else L)
    predrilled = pilot_d is not None and float(pilot_d) > 0
    inputs = tuple(x for x in (part.name, against.name) if x)

    # --- 1. Геометрия захода и невыход острия (poke_through) ---
    min_rem = math.inf
    max_rem = -math.inf
    min_pen = math.inf
    t1_list: list[float] = []
    pen_list: list[float] = []
    for i, pt in enumerate(pts):
        span1 = _measure_solid_span_along_ray(part, pt, av, d)
        span2 = _measure_solid_span_along_ray(against, pt, av, d)
        if span1 is None:
            raise ValueError(f"точка {i + 1} {tuple(round(x, 2) for x in pt)}: луч вдоль {axis} не пересекает деталь {part.name!r}")
        if span2 is None:
            raise ValueError(f"точка {i + 1} {tuple(round(x, 2) for x in pt)}: луч вдоль {axis} не попадает в базовую деталь {against.name!r}")
        s1_in, s1_out = span1
        s2_in, s2_out = span2
        t1 = max(0.5, s1_out - max(0.0, s1_in))
        gap = max(0.0, s2_in - s1_out)
        t2_avail = max(0.5, s2_out - s2_in)
        t_pen = L - t1 - gap
        t_rem = t2_avail - t_pen
        t1_list.append(t1)
        pen_list.append(max(0.0, t_pen))
        min_rem = min(min_rem, t_rem)
        max_rem = max(max_rem, t_rem)
        min_pen = min(min_pen, t_pen)

    min_rem_req = max(3.0, 0.75 * d)
    min_pen_req = 4.0 * d if kind != "bolt" else 0.0
    if kind == "bolt":
        min_out = -max_rem
        poke_msg = (
            f"{name} (болт): минимальный выход стержня за базовую деталь {min_out:.1f} мм — "
            f"{'достаточно под гайку' if min_out >= d else 'МАЛО под шайбу и гайку'}"
        )
        poke_status = "pass" if min_out >= d else "fail"
        poke_val, poke_thr, poke_op = min_out, d, ">="
    else:
        if min_rem < min_rem_req:
            poke_status = "fail"
            if min_rem <= 0:
                poke_msg = (
                    f"{name}: ОСТРИЁ ВЫХОДИТ НАРУЖУ на {-min_rem:.1f} мм "
                    f"(длина {L:g} мм > толщина {min(t1_list):.1f} + база; нужен остаток ≥ {min_rem_req:.1f} мм)"
                )
            else:
                poke_msg = (
                    f"{name}: остаток стенки за остриём {min_rem:.1f} мм < {min_rem_req:.1f} мм — "
                    f"риск прокола/скола обратной стороны"
                )
            poke_val, poke_thr, poke_op = min_rem, min_rem_req, ">="
        elif min_pen < min_pen_req:
            poke_status = "fail"
            poke_msg = (
                f"{name}: заход в базу {min_pen:.1f} мм < {min_pen_req:.1f} мм (4·d) — "
                f"шуруп держится слишком мелко"
            )
            poke_val, poke_thr, poke_op = min_pen, min_pen_req, ">="
        else:
            poke_status = "pass"
            poke_msg = (
                f"{name}: заход в базу {min_pen:.1f} мм, остаток за остриём {min_rem:.1f} мм "
                f"≥ {min_rem_req:.1f} мм — в допуске"
            )
            poke_val, poke_thr, poke_op = min_rem, min_rem_req, ">="

    res_poke = _mk(
        f"{name}.выход_острия", "Заход крепежа и невыход острия", poke_status, poke_msg,
        value=round(poke_val, 3), unit="mm", op=poke_op, threshold=round(poke_thr, 3),
        inputs=inputs,
    )

    # --- 2. Краевые расстояния и раскалываемость породы (edge_distances) ---
    min_a_end = math.inf
    min_a_edge = math.inf
    for pt, t1, tpen in zip(pts, t1_list, pen_list):
        probe_pt = pt + av * (t1 + min(max(2.0, tpen * 0.5), 10.0))
        a_end, a_edge = _edge_distances_at_point(against, probe_pt, av, g2)
        min_a_end = min(min_a_end, a_end)
        min_a_edge = min(min_a_edge, a_edge)

    min_spacing = math.inf
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            min_spacing = min(min_spacing, float(np.linalg.norm(pts[i] - pts[j])))

    split_cls = mat2.splitting_class
    if split_cls == "none":
        req_end, req_edge, req_space = 1.2 * d, 1.2 * d, 2.2 * d
    elif split_cls == "must_predrill":
        req_end, req_edge, req_space = (7.0 * d, 3.0 * d, 5.0 * d)
    elif split_cls == "high_split":
        req_end = (7.0 * d) if predrilled else (10.0 * d)
        req_edge = (3.0 * d) if predrilled else (4.0 * d)
        req_space = (5.0 * d) if predrilled else (7.0 * d)
    else:
        req_end, req_edge, req_space = 7.0 * d, 3.0 * d, 5.0 * d

    edge_issues: list[str] = []
    edge_status = "pass"
    edge_sev = "blocking"
    if split_cls == "must_predrill" and not predrilled and kind in ("screw", "confirmate"):
        edge_status = "fail"
        edge_issues.append(
            f"порода «{mat2.name}» ({split_cls}) требует обязательного направляющего сверления "
            f"`pilot_d_mm` (без сверла деталь расколется или сорвёт головку шурупа)"
        )
    if min_a_end < req_end:
        edge_status = "fail"
        edge_issues.append(f"отступ до торца {min_a_end:.1f} мм < {req_end:.1f} мм")
    if min_a_edge < req_edge:
        edge_status = "fail"
        edge_issues.append(f"отступ до кромки {min_a_edge:.1f} мм < {req_edge:.1f} мм")
    if len(pts) > 1 and min_spacing < req_space:
        edge_status = "fail"
        edge_issues.append(f"шаг между метизами {min_spacing:.1f} мм < {req_space:.1f} мм")
    if (edge_status == "pass" and split_cls == "high_split"
            and not predrilled and kind in ("screw", "confirmate")):
        edge_status = "warn"
        edge_sev = "warn"
        edge_issues.append(
            f"порода «{mat2.name}» склонна к раскалыванию поздней древесины без засверливания — "
            f"добавьте `pilot_d_mm` ≈ {0.65 * d:.1f} мм"
        )

    if edge_issues:
        edge_msg = f"{name} ({mat2.name}): " + "; ".join(edge_issues)
    else:
        edge_msg = (
            f"{name} ({mat2.name}): отступы торец {min_a_end:.1f} мм (≥ {req_end:.1f}), "
            f"кромка {min_a_edge:.1f} мм (≥ {req_edge:.1f})"
            + (f", шаг {min_spacing:.1f} мм" if len(pts) > 1 else "")
            + " — в допуске"
        )
    res_edge = _mk(
        f"{name}.отступы_и_раскол", "Краевые расстояния и риск раскалывания породы",
        edge_status, edge_msg,
        value=round(min(min_a_end, min_a_edge), 3), unit="mm", op=">=",
        threshold=round(req_edge, 3), inputs=inputs, severity=edge_sev,
    )

    # --- 3. Непересечение метизов (fastener_collision) ---
    segments: list[tuple[str, np.ndarray, np.ndarray, float]] = [
        (f"{name}#{i + 1}", pt, pt + av * L, d / 2.0) for i, pt in enumerate(pts)
    ]
    for oi, other in enumerate(other_fasteners or []):
        o_av = np.asarray(axis_vector(other["axis"]), dtype=float)
        o_L = float(other["length"])
        o_r = float(other["d_outer"]) / 2.0
        o_lbl = str(other.get("name") or f"другой#{oi + 1}")
        for oj, opt in enumerate(other["positions"]):
            op = np.asarray(opt, dtype=float)
            segments.append((f"{o_lbl}#{oj + 1}", op, op + o_av * o_L, o_r))

    min_clear = math.inf
    clash_pair = ("", "")
    for i in range(len(segments)):
        for j in range(i + 1, len(segments)):
            n1, a0, a1, r1 = segments[i]
            n2, b0, b1, r2 = segments[j]
            clear = _segment_distance_3d(a0, a1, b0, b1) - (r1 + r2)
            if clear < min_clear:
                min_clear = clear
                clash_pair = (n1, n2)

    if len(segments) <= 1:
        res_col = _mk(
            f"{name}.пересечение_крепежа", "Непересечение метизов", "pass",
            f"{name}: одиночный метиз — столкновений нет", inputs=inputs,
        )
    else:
        col_ok = min_clear >= 1.5
        col_msg = (
            f"{name}: зазор между метизами {min_clear:.1f} мм ≥ 1.5 мм ({clash_pair[0]} ↔ {clash_pair[1]})"
            if col_ok else
            f"{name}: СТОЛКНОВЕНИЕ метизов {clash_pair[0]} и {clash_pair[1]} (зазор {min_clear:.1f} мм < 1.5 мм)"
        )
        res_col = _mk(
            f"{name}.пересечение_крепежа", "Непересечение метизов",
            "pass" if col_ok else "fail", col_msg,
            value=round(min_clear, 3), unit="mm", op=">=", threshold=1.5, inputs=inputs,
        )

    # --- 4. Распределение нагрузки и прочность по Йохансену + вырыву ---
    centroid = np.mean(pts, axis=0)
    u_ax, v_ax = _orthonormal_basis(av)
    rel_u = np.array([float(np.dot(p - centroid, u_ax)) for p in pts])
    rel_v = np.array([float(np.dot(p - centroid, v_ax)) for p in pts])
    I_u = float(np.sum(rel_v ** 2))
    I_v = float(np.sum(rel_u ** 2))
    I_p = float(np.sum(rel_u ** 2 + rel_v ** 2))

    # Разложение глобальной силы/момента на осевую (вырыв вдоль -av) и сдвиг (u, v).
    # ВНИМАНИЕ: вкручивание идёт по `av`, поэтому ВЫРЫВ тянет деталь в направлении `-av`!
    n_tot = max(0.0, float(np.dot(f_vec, -av)))
    v_u_tot = float(np.dot(f_vec, u_ax))
    v_v_tot = float(np.dot(f_vec, v_ax))
    m_u = float(np.dot(m_vec, u_ax))
    m_v = float(np.dot(m_vec, v_ax))
    m_t = float(np.dot(m_vec, av))

    t1_med = float(np.median(t1_list))
    t_pen_min = max(0.5, float(min(pen_list)))
    l_ef = min(tl, t_pen_min)
    cap = compute_fastener_capacity(
        mat_part=mat1, mat_against=mat2,
        d_outer_mm=d, d_root_mm=d_root,
        t1_mm=t1_med, t_pen_mm=t_pen_min, l_ef_mm=l_ef,
        head_d_mm=hd, kind=kind, predrilled=predrilled,
        yield_moment_nmm=yield_moment_nmm, steel_f_uk_mpa=steel_f_uk_mpa,
        axis_vec=av, grain_against_vec=g2, service_duration=service_duration,
    )

    n_fast = len(pts)
    max_util = 0.0
    worst_V = 0.0
    worst_N = 0.0
    for i in range(n_fast):
        vu = v_u_tot / n_fast + (-m_t * rel_v[i] / I_p if I_p > 1e-6 else 0.0)
        vv = v_v_tot / n_fast + (m_t * rel_u[i] / I_p if I_p > 1e-6 else 0.0)
        V_i = math.hypot(vu, vv)
        N_i = n_tot / n_fast
        # Вырыв вдоль -av: момент r × (-N_i·av) = (-rel_v·N_i)·u_ax + (rel_u·N_i)·v_ax.
        if I_u > 1e-6:
            N_i -= m_u * rel_v[i] / I_u
        if I_v > 1e-6:
            N_i += m_v * rel_u[i] / I_v
        N_i = max(0.0, N_i)
        u_v = V_i / max(cap.F_v_rd, 1e-6)
        u_n = N_i / max(cap.F_ax_rd, 1e-6)
        util = math.hypot(u_v, u_n)
        if util >= max_util:
            max_util = util
            worst_V, worst_N = V_i, N_i

    sf_actual = (1.0 / max_util) if max_util > 1e-9 else float("inf")
    strength_ok = sf_actual >= sf_req
    end_note = (
        f" ВНИМАНИЕ: вкручивание в торец вдоль волокон (α={cap.end_grain_angle_deg:.0f}°) — "
        f"вырыв ослаблен в ~2.5×, рассмотрите поперечный шкант-бочонок или уголок."
        if cap.is_end_grain else ""
    )
    sf_txt = f"{sf_actual:.2f}×" if math.isfinite(sf_actual) else "∞ (нагрузка 0 Н)"
    str_msg = (
        f"{name} ({n_fast} шт., {mat1.name} → {mat2.name}): "
        f"срез {worst_V:.1f}/{cap.F_v_rd:.0f} Н ({cap.governing_shear_mode}), "
        f"вырыв {worst_N:.1f}/{cap.F_ax_rd:.0f} Н, K_ser={cap.K_ser:.0f} Н/мм, "
        f"запас {sf_txt} (нужно ≥ {sf_req:.2f}×).{end_note}"
    )
    res_str = _mk(
        f"{name}.прочность", "Прочность крепежа (Йохансен + вырыв)",
        "pass" if strength_ok else "fail", str_msg,
        value=round(sf_actual, 3) if math.isfinite(sf_actual) else None,
        unit="×", op=">=", threshold=round(sf_req, 3), inputs=inputs,
        duration_ms=(time.perf_counter() - t0) * 1000,
    )
    return [res_poke, res_edge, res_col, res_str]


def find_contact_patch(part: Solid, against: Solid, *, gap: float = 0.6) -> ContactPatch | None:
    """Найти плоское пятно контакта между двумя касающимися телами `part` и `against`."""
    lo1, hi1 = bbox(part)
    lo2, hi2 = bbox(against)

    # Проверяем три координатные оси на соприкосновение граней габаритных ящиков.
    best: ContactPatch | None = None
    section_fns = (section_yz, section_xz, section_xy)

    for ax in range(3):
        # Два возможных контакта: hi2 ≈ lo1 (нормаль +ax) или hi1 ≈ lo2 (нормаль -ax).
        candidates = [
            (0.5 * (hi2[ax] + lo1[ax]), abs(lo1[ax] - hi2[ax]), +1.0),
            (0.5 * (hi1[ax] + lo2[ax]), abs(lo2[ax] - hi1[ax]), -1.0),
        ]
        for plane_c, dist, sign in candidates:
            if dist > gap:
                continue
            eps = max(0.15, dist * 0.5 + 0.15)
            # Режем каждое тело чуть внутрь от плоскости стыка.
            s_part = section_fns[ax](part, plane_c + sign * eps)
            s_ag = section_fns[ax](against, plane_c - sign * eps)
            if s_part.is_empty or s_ag.is_empty:
                continue
            inter = s_part.intersection(s_ag)
            if inter.is_empty or inter.area <= 1.0:
                continue
            A, cu, cv, Iuu, Ivv, _Iuv = section_moments(inter)
            minx, miny, maxx, maxy = inter.bounds
            u_ext = maxx - minx
            v_ext = maxy - miny
            if ax == 0:
                centroid = (plane_c, cu, cv)
                normal = (sign, 0.0, 0.0)
            elif ax == 1:
                centroid = (cu, plane_c, cv)
                normal = (0.0, sign, 0.0)
            else:
                centroid = (cu, cv, plane_c)
                normal = (0.0, 0.0, sign)
            patch = ContactPatch(
                area_mm2=float(A),
                centroid=centroid,
                normal=normal,
                plane_axis=ax,
                plane_coord=float(plane_c),
                I_u=float(max(Iuu, 1e-6)),
                I_v=float(max(Ivv, 1e-6)),
                J_p=float(max(Iuu + Ivv, 1e-6)),
                u_extent=float(u_ext),
                v_extent=float(v_ext),
                polygon=inter,
            )
            if best is None or patch.area_mm2 > best.area_mm2:
                best = patch
    return best


def glue_joint(
    *,
    part: Solid,
    against: Solid,
    material_part: str,
    material_against: str,
    adhesive: str = "PVA_D3",
    shear_strength_mpa: float | None = None,
    peel_strength_mpa: float | None = None,
    force: list[float] | tuple[float, float, float] = (0.0, 0.0, 0.0),
    moment: list[float] | tuple[float, float, float] = (0.0, 0.0, 0.0),
    grain_part: str = "auto",
    grain_against: str = "auto",
    service_duration: str = "long_term",
    safety: float = 1.5,
    gap: float = 0.6,
    name: str = "клей",
) -> list[CheckResult]:
    """Проверка клеевого соединения: пятно контакта, направление волокон, поводка, сдвиг и отрыв."""
    t0 = time.perf_counter()
    sf_req = _positive(safety, "safety")
    f_vec = _vec3(force, "force")
    m_vec = _vec3(moment, "moment")
    mat1 = _require_material(material_part, "склеиваемой детали")
    mat2 = _require_material(material_against, "базовой детали")

    adh_key = str(adhesive).strip().upper()
    adh_cat = ADHESIVE_CATALOG.get(adh_key)
    if shear_strength_mpa is None:
        if adh_cat is None:
            raise ValueError(f"неизвестный клей {adhesive!r}; задайте shear_strength_mpa явно")
        tau_adh = adh_cat.shear_strength_mpa
    else:
        tau_adh = _positive(shear_strength_mpa, "shear_strength_mpa")
    if peel_strength_mpa is None:
        if adh_cat is None:
            raise ValueError(f"неизвестный клей {adhesive!r}; задайте peel_strength_mpa явно")
        peel_adh = adh_cat.peel_strength_mpa
    else:
        peel_adh = _positive(peel_strength_mpa, "peel_strength_mpa")

    inputs = tuple(x for x in (part.name, against.name) if x)
    patch = find_contact_patch(part, against, gap=gap)
    if patch is None:
        return [_mk(
            f"{name}.пятно", "Клеевое пятно контакта", "fail",
            f"{name}: детали {part.name!r} и {against.name!r} не соприкасаются (зазор > {gap:g} мм) — склеить невозможно",
            inputs=inputs, duration_ms=(time.perf_counter() - t0) * 1000,
        )]

    n_vec = np.asarray(patch.normal, dtype=float)
    g1 = resolve_grain_vector(part, grain_part)
    g2 = resolve_grain_vector(against, grain_against)

    # Проверка склейки в торец (end-grain: угол между волокнами и нормалью < 25°).
    end_grain_parts: list[str] = []
    if g1 is not None and mat1.kind == "wood":
        ang1 = math.degrees(math.acos(min(1.0, abs(float(np.dot(g1, n_vec))))))
        if ang1 < 25.0:
            end_grain_parts.append(part.name or "деталь 1")
    if g2 is not None and mat2.kind == "wood":
        ang2 = math.degrees(math.acos(min(1.0, abs(float(np.dot(g2, n_vec))))))
        if ang2 < 25.0:
            end_grain_parts.append(against.name or "деталь 2")

    end_grain_factor = 0.25 if end_grain_parts else 1.0
    results: list[CheckResult] = []

    if end_grain_parts:
        results.append(_mk(
            f"{name}.торец", "Направление волокон в клеевом шве", "warn",
            f"{name}: Клей в торец древесины ({', '.join(end_grain_parts)}) не несёт изгиб — "
            f"прочность снижена в 4×; добавьте шкант, шип-паз или шуруп",
            severity="warn", inputs=inputs,
        ))

    # Проверка перекрёстной поводки массива шириной > 100 мм.
    if (mat1.kind == "wood" and mat2.kind == "wood"
            and g1 is not None and g2 is not None
            and abs(float(np.dot(g1, g2))) < 0.35
            and max(patch.u_extent, patch.v_extent) > 100.0):
        results.append(_mk(
            f"{name}.поводка", "Сезонная поводка перекрёстных волокон", "warn",
            f"{name}: перекрёстная склейка массива шириной {max(patch.u_extent, patch.v_extent):.0f} мм > 100 мм — "
            f"возможны трещины при изменении влажности; используйте пазы/сухари с ходом",
            severity="warn", value=round(max(patch.u_extent, patch.v_extent), 1),
            unit="mm", op="<=", threshold=100.0, inputs=inputs,
        ))

    # Расчёт касательных (сдвиг + кручение) и отрывных (peel + изгиб) напряжений.
    # Предел шва лимитируется слабейшим из: сам клей или дерево рядом со швом!
    kmod = min(k_mod_for_duration(mat1, service_duration),
               k_mod_for_duration(mat2, service_duration))
    tau_allow = min(tau_adh, kmod * mat1.f_v, kmod * mat2.f_v) * end_grain_factor
    peel_allow = min(peel_adh, kmod * mat1.f_t90, kmod * mat2.f_t90) * end_grain_factor

    f_norm = float(np.dot(f_vec, n_vec))
    f_shear_vec = f_vec - f_norm * n_vec
    V = float(np.linalg.norm(f_shear_vec))
    N_pull = max(0.0, f_norm)

    # Моменты: кручение в плоскости стыка вокруг n_vec и изгиб вокруг осей u, v сечения.
    # section_yz → (u=Y, v=Z), section_xz → (u=X, v=Z), section_xy → (u=X, v=Y).
    # В section_moments: I_u = Iuu = ∫(u-cu)² dA (сопротивляется изгибу вокруг v, плечо u_ext/2),
    # I_v = Ivv = ∫(v-cv)² dA (сопротивляется изгибу вокруг u, плечо v_ext/2).
    m_torsion = abs(float(np.dot(m_vec, n_vec)))
    if patch.plane_axis == 0:
        u_ax = np.array([0.0, 1.0, 0.0])
        v_ax = np.array([0.0, 0.0, 1.0])
    elif patch.plane_axis == 1:
        u_ax = np.array([1.0, 0.0, 0.0])
        v_ax = np.array([0.0, 0.0, 1.0])
    else:
        u_ax = np.array([1.0, 0.0, 0.0])
        v_ax = np.array([0.0, 1.0, 0.0])
    m_u = abs(float(np.dot(m_vec, u_ax)))
    m_v = abs(float(np.dot(m_vec, v_ax)))

    r_max = 0.5 * math.hypot(patch.u_extent, patch.v_extent)
    tau_max = V / patch.area_mm2 + (m_torsion * r_max / patch.J_p)
    sigma_peel = (
        N_pull / patch.area_mm2
        + m_u * (patch.v_extent * 0.5) / patch.I_v
        + m_v * (patch.u_extent * 0.5) / patch.I_u
    )

    util = math.hypot(tau_max / max(tau_allow, 1e-6), sigma_peel / max(peel_allow, 1e-6))
    sf_actual = (1.0 / util) if util > 1e-9 else float("inf")
    ok = sf_actual >= sf_req
    sf_txt = f"{sf_actual:.2f}×" if math.isfinite(sf_actual) else "∞ (нагрузка 0 Н)"

    results.append(_mk(
        f"{name}.прочность", "Прочность клеевого шва (сдвиг + отрыв)",
        "pass" if ok else "fail",
        f"{name} ({adh_key}, пятно {patch.area_mm2:.0f} мм²): "
        f"сдвиг τ={tau_max:.3f}/{tau_allow:.2f} МПа, отрыв σ={sigma_peel:.3f}/{peel_allow:.2f} МПа, "
        f"запас {sf_txt} (нужно ≥ {sf_req:.2f}×)",
        value=round(sf_actual, 3) if math.isfinite(sf_actual) else None,
        unit="×", op=">=", threshold=round(sf_req, 3), inputs=inputs,
        duration_ms=(time.perf_counter() - t0) * 1000,
    ))
    return results
