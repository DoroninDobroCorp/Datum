"""Автоматическое построение пространственной стержневой/пластинчатой модели `PyNite.FEModel3D`.

Ключевые отличия от наивного вызова решателя:
  1. Свойства каждой детали берутся индивидуально по её породе `Stock.material`
     из `datum.doc.materials` (обычная сосна ≠ орегонская сосна ≠ берёзовая фанера).
  2. Сечения вычисляются по реальному 2D-срезу 3D-тела (формулы Грина + Сен-Венана,
     с опциональным делегированием в `sectionproperties`, если установлен).
  3. Стыки деталей моделируются не жёстким склеиванием, а упругими узловыми
     связями с реальной линейной ($k_v = \\sum K_{\\text{ser}}$) и угловой
     ($k_\\theta = \\sum K_{\\text{ser}} r_i^2 + k_{\\theta,\\text{клей}}$) жёсткостью.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from datum.checks.joints import (
    compute_fastener_k_ser,
    find_contact_patch,
)
from datum.doc.connections import (
    Connection,
    FASTENER_KINDS,
    axis_vector,
    connection_referenced_params,
    resolve_connection,
)
from datum.doc.loads import Loads, direction_vector
from datum.doc.materials import WorkshopMaterial, resolve_workshop_material
from datum.geom.measure import bbox, extents, section_moments, section_xy, section_xz, section_yz, vol
from datum.geom.solid import Solid

__all__ = [
    "SectionProps",
    "PartElement",
    "JointLink",
    "FrameBuild",
    "compute_section_props",
    "build_frame_model",
]

# Небольшая контактная жёсткость сухого торца без клея (Н·мм/рад): не даёт матрице
# стать численно вырожденной при 1 шурупе, но честно пропускает сильный боковой увод (racking)!
_DRY_CONTACT_K_THETA = 5_000.0
_UNDECLARED_TOUCH_K_V = 800.0
_UNDECLARED_TOUCH_K_THETA = 15_000.0
_LINK_LENGTH_MM = 1.0


@dataclass(frozen=True)
class SectionProps:
    """Геометрические характеристики поперечного сечения стержня/пластины."""

    area_mm2: float
    I_y: float                  # момент инерции относительно локальной оси y (перпендикулярной изгибу в Z)
    I_z: float                  # момент инерции относительно локальной оси z
    J: float                    # крутильная жёсткость Сен-Венана, мм⁴
    W_y: float                  # минимальный момент сопротивления по y, мм³
    W_z: float                  # минимальный момент сопротивления по z, мм³
    width_mm: float
    thickness_mm: float


@dataclass(frozen=True)
class PartElement:
    """Представление одной детали проекта в расчётной схеме."""

    name: str
    role: str                                       # "member" | "plate"
    material: WorkshopMaterial
    long_axis: int                                  # 0=X, 1=Y, 2=Z
    span_mm: float
    width_mm: float
    thickness_mm: float
    bbox_lo: tuple[float, float, float]
    bbox_hi: tuple[float, float, float]
    mass_g: float
    section: SectionProps
    member_names: tuple[str, ...] = ()
    node_names: tuple[str, ...] = ()
    support_nodes: tuple[str, ...] = ()
    grain_dir: str = "auto"


@dataclass(frozen=True)
class JointLink:
    """Упругая связь между двумя деталями в расчётной модели."""

    id: str
    part_a: str
    part_b: str
    member_name: str
    node_a: str
    node_b: str
    position: tuple[float, float, float]
    k_v_n_mm: float
    k_theta_nmm_rad: float
    k_axial_n_mm: float
    connections: tuple[Connection, ...] = ()
    has_glue: bool = False
    n_fasteners: int = 0


@dataclass
class FrameBuild:
    """Собранная 3D-модель `PyNite.FEModel3D` вместе с отображением на детали и стыки."""

    model: Any                                      # Pynite.FEModel3D
    parts: dict[str, PartElement]
    links: list[JointLink]
    loads: Loads
    applied_forces: dict[str, np.ndarray] = field(default_factory=dict)
    support_nodes: dict[str, list[tuple[str, str, float | None]]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _saint_venant_rect_J(b: float, h: float) -> float:
    """Крутильная постоянная Сен-Венана прямоугольного сечения b × h."""
    a, c = max(b, h), min(b, h)
    r = c / max(a, 1e-9)
    # Аппроксимация Роарка (точность < 0.5% для любого соотношения сторон).
    beta = 1.0 / 3.0 - 0.21 * r * (1.0 - (r ** 4) / 12.0)
    return max(beta * a * (c ** 3), 1e-3)


def compute_section_props(solid: Solid, long_axis: int) -> SectionProps:
    """Вычислить характеристики сечения перпендикулярно `long_axis` по реальному 3D-телу."""
    lo, hi = bbox(solid)
    mid = 0.5 * (lo[long_axis] + hi[long_axis])
    sec_fn = (section_yz, section_xz, section_xy)[long_axis]
    geom = sec_fn(solid, mid)
    if geom.is_empty or geom.area <= 1e-3:
        # Запасной срез со смещением, если ровно посередине попалось отверстие.
        for frac in (0.35, 0.65, 0.25, 0.75):
            geom = sec_fn(solid, lo[long_axis] + frac * (hi[long_axis] - lo[long_axis]))
            if not geom.is_empty and geom.area > 1e-3:
                break

    ext = [hi[i] - lo[i] for i in range(3)]
    other = [i for i in range(3) if i != long_axis]
    b_box = ext[other[0]]
    h_box = ext[other[1]]

    if geom.is_empty or geom.area <= 1e-3:
        area = max(b_box * h_box, 1.0)
        I_u = b_box * (h_box ** 3) / 12.0
        I_v = h_box * (b_box ** 3) / 12.0
        J = _saint_venant_rect_J(b_box, h_box)
        W_u = I_u / max(h_box * 0.5, 1e-3)
        W_v = I_v / max(b_box * 0.5, 1e-3)
        return SectionProps(area, I_u, I_v, J, W_u, W_v, max(b_box, h_box), min(b_box, h_box))

    A, cu, cv, Iuu, Ivv, _Iuv = section_moments(geom)
    minu, minv, maxu, maxv = geom.bounds
    du = max(abs(maxu - cu), abs(cu - minu), 1e-3)
    dv = max(abs(maxv - cv), abs(cv - minv), 1e-3)
    # В section_moments: Iuu = ∫(u-cu)² dA (изгиб вокруг оси v), Ivv = ∫(v-cv)² dA (изгиб вокруг оси u).
    # Для балки вдоль X (section_yz: u=Y, v=Z):
    #   изгиб под вертикальной силой FZ происходит вокруг глобальной оси Y → момент инерции ∫(z-cz)² dA = Ivv!
    #   изгиб под боковой силой FY происходит вокруг глобальной оси Z → момент инерции ∫(y-cy)² dA = Iuu!
    # Для балки вдоль Y (section_xz: u=X, v=Z):
    #   изгиб в плоскости Z → Ivv; изгиб в плоскости X → Iuu.
    # Для стойки вдоль Z (section_xy: u=X, v=Y):
    #   изгиб в X → Iuu, изгиб в Y → Ivv.
    # Оцениваем J: для тонкостенного профиля (заполнение прямоугольника < 55%) используем формулу
    # открытого тонкостенного сечения Σ(l_i t³)/3, иначе прямоугольную формулу Сен-Венана.
    fill = A / max((maxu - minu) * (maxv - minv), 1e-6)
    if fill < 0.55 and geom.length > 1e-3:
        t_eff = max(2.0 * A / geom.length, 0.5)
        J = max((geom.length * 0.5) * (t_eff ** 3) / 3.0, 1e-3)
    else:
        J = _saint_venant_rect_J(maxu - minu, maxv - minv)

    if long_axis in (0, 1):
        # PyNite: для горизонтальных балок вдоль X или Y локальная ось z — горизонтальная (в плоскости XY),
        # локальная y — вертикальная (+Z? В PyNite при X-балке, как мы проверили, FZ гнёт по Iy!).
        I_y = max(Ivv, 1e-3)     # сопротивление вертикальному изгибу (Z)
        I_z = max(Iuu, 1e-3)     # сопротивление горизонтальному изгибу
        W_y = I_y / dv
        W_z = I_z / du
    else:
        I_y = max(Iuu, 1e-3)
        I_z = max(Ivv, 1e-3)
        W_y = I_y / du
        W_z = I_z / dv

    return SectionProps(
        area_mm2=float(A),
        I_y=float(I_y),
        I_z=float(I_z),
        J=float(J),
        W_y=float(W_y),
        W_z=float(W_z),
        width_mm=float(max(maxu - minu, maxv - minv)),
        thickness_mm=float(min(maxu - minu, maxv - minv)),
    )


def _material_for_part(project, part_name: str, values: dict[str, float]) -> WorkshopMaterial:
    """Получить свойства породы/материала для конкретной детали с учётом переопределений параметров."""
    pdef = project.parts[part_name]
    mat: WorkshopMaterial | None = None
    if pdef.stock is not None:
        mat = resolve_workshop_material(pdef.stock.material)
        if mat is None:
            raise ValueError(
                f"деталь {part_name!r}: неизвестный материал заготовки {pdef.stock.material!r} — "
                f"выберите породу/металл из каталога материалов (например, «Сосна обыкновенная», "
                f"«Орегонская сосна», «Берёзовая фанера», «Сталь»)"
            )
    if mat is None:
        # Печатная/нестандартная деталь без Stock: требуем явные параметры MAT_* в проекте (без скрытых констант).
        missing = [k for k in ("MAT_E", "MAT_DENSITY", "MAT_TENSILE_Z") if k not in values]
        if "MAT_NU" not in values and "MAT_POISSON" not in values:
            missing.append("MAT_NU")
        if missing:
            raise ValueError(
                f"деталь {part_name!r} не имеет заготовки Stock и в проекте не заданы параметры "
                f"материала {', '.join(missing)} — укажите Stock или задайте параметры в params/base.yaml"
            )
        e_val = float(values["MAT_E"])
        dens = float(values["MAT_DENSITY"])
        tens = float(values["MAT_TENSILE_Z"])
        nu_val = float(values["MAT_NU"]) if "MAT_NU" in values else float(values["MAT_POISSON"])
        k_def_val = float(values["MAT_K_DEF"]) if "MAT_K_DEF" in values else 0.0
        return WorkshopMaterial(
            code="PROJECT_MAT", name="Материал проекта",
            kind="sheet_wood", isotropic=True, aliases=(),
            density=dens, density_range=(dens * 0.95, dens * 1.05),
            E_L=e_val, E_L_range=(e_val * 0.9, e_val * 1.1),
            E_90=e_val, G=e_val / (2.0 * (1.0 + nu_val)), nu_LT=nu_val,
            f_m=tens, f_c0=tens, f_t0=tens, f_c90=tens, f_t90=tens, f_v=tens * 0.58,
            k_def=k_def_val, k_mod_long=1.0, k_mod_medium=1.0, k_mod_short=1.0, k_mod_inst=1.0,
            splitting_class="none", ref="параметры проекта",
        )
    # Подхватываем переопределения MAT_<CODE>_* из параметров проекта (для развёрток и замеров!).
    p = f"MAT_{mat.code}_"
    return WorkshopMaterial(
        code=mat.code, name=mat.name, kind=mat.kind, isotropic=mat.isotropic,
        aliases=mat.aliases,
        density=values.get(f"{p}DENSITY", mat.density),
        density_range=mat.density_range,
        E_L=values.get(f"{p}E_L", mat.E_L),
        E_L_range=mat.E_L_range,
        E_90=values.get(f"{p}E_90", mat.E_90),
        G=values.get(f"{p}G", mat.G),
        nu_LT=values.get(f"{p}NU", mat.nu_LT),
        f_m=values.get(f"{p}F_M", mat.f_m),
        f_c0=values.get(f"{p}F_C0", mat.f_c0),
        f_t0=values.get(f"{p}F_T0", mat.f_t0),
        f_c90=values.get(f"{p}F_C90", mat.f_c90),
        f_t90=values.get(f"{p}F_T90", mat.f_t90),
        f_v=values.get(f"{p}F_V", mat.f_v),
        k_def=values.get(f"{p}K_DEF", mat.k_def),
        k_mod_long=values.get(f"{p}K_MOD_LONG", mat.k_mod_long),
        k_mod_medium=mat.k_mod_medium,
        k_mod_short=values.get(f"{p}K_MOD_SHORT", mat.k_mod_short),
        k_mod_inst=mat.k_mod_inst,
        splitting_class=mat.splitting_class,
        ref=mat.ref, G_r=values.get(f"{p}G_R", mat.G_r) if mat.G_r is not None else None,
        f_vr=values.get(f"{p}F_VR", mat.f_vr) if mat.f_vr is not None else None,
        note=mat.note,
    )


def _node_coords_for_part(
    solid: Solid,
    long_axis: int,
    extra_coords: list[float],
    *,
    is_support: bool,
    support_face: str,
) -> list[tuple[float, float, float]]:
    """Построить отсортированный список опорных/стыковых узлов на осевой линии детали."""
    lo, hi = bbox(solid)
    ctr = [0.5 * (lo[i] + hi[i]) for i in range(3)]
    c0, c1 = lo[long_axis], hi[long_axis]
    span = c1 - c0

    # Для вертикальной опоры, стоящей на полу (z_min), линия идёт по Z от z_min до z_max,
    # даже если её ширина по Y больше высоты по Z (как у опор в examples/workshop!).
    coords = [c0, 0.5 * (c0 + c1), c1]
    for s in extra_coords:
        if c0 - 1.0 <= s <= c1 + 1.0:
            coords.append(max(c0, min(c1, float(s))))
    coords.sort()
    # Сливаем слишком близкие узлы (< max(2.0 мм, 2% пролёта)), но сохраняем крайние.
    tol = max(2.0, min(8.0, span * 0.03))
    merged = [coords[0]]
    for x in coords[1:]:
        if x - merged[-1] >= tol:
            merged.append(x)
        else:
            # Если последний — край детали, сдвигаем к краю.
            if abs(x - c1) < 1e-6:
                merged[-1] = c1
    if len(merged) < 2:
        merged = [c0, c1]

    pts = []
    for s in merged:
        pt = list(ctr)
        pt[long_axis] = s
        pts.append((float(pt[0]), float(pt[1]), float(pt[2])))
    return pts


def _project_point_onto_line(
    pt: tuple[float, float, float],
    lo: tuple[float, float, float],
    hi: tuple[float, float, float],
    axis: int,
) -> float:
    return max(lo[axis], min(hi[axis], float(pt[axis])))


def _pair_key(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a <= b else (b, a)


def _compute_joint_stiffness(
    conns: list[Connection],
    mat_a: WorkshopMaterial,
    mat_b: WorkshopMaterial,
    solid_a: Solid,
    solid_b: Solid,
) -> tuple[float, float, float, bool, int, tuple[float, float, float]]:
    """Вычислить (k_v, k_theta, k_axial, has_glue, n_fasteners, position) для стыка пары деталей."""
    k_v = 0.0
    k_theta = 0.0
    k_axial = 0.0
    has_glue = False
    all_pts: list[np.ndarray] = []
    fastener_k_pts: list[tuple[np.ndarray, float]] = []

    for c in conns:
        if c.kind in FASTENER_KINDS and c.fastener is not None:
            k_ser = compute_fastener_k_ser(mat_a, mat_b, float(c.fastener.d_outer_mm), kind=c.kind)
            for p in c.positions:
                arr = np.asarray(p, dtype=float)
                all_pts.append(arr)
                fastener_k_pts.append((arr, k_ser))
                k_v += k_ser
                # Осевая жёсткость шурупа ~2.5·K_ser.
                k_axial += 2.5 * k_ser
        elif c.kind == "glue":
            has_glue = True
            patch = find_contact_patch(solid_a, solid_b)
            if patch is not None:
                all_pts.append(np.asarray(patch.centroid, dtype=float))
                # Клеевой шов толщиной ~0.2 мм с эффективной глубиной вовлечения древесины ~6 мм.
                g_eff = min(mat_a.G, mat_b.G)
                e_eff = min(mat_a.E_90, mat_b.E_90)
                t_eff = 6.0
                k_v += g_eff * patch.area_mm2 / t_eff
                k_axial += e_eff * patch.area_mm2 / t_eff
                k_theta += e_eff * min(patch.I_u, patch.I_v) / t_eff
        elif c.kind in ("weld", "bracket"):
            patch = find_contact_patch(solid_a, solid_b)
            if patch is not None:
                all_pts.append(np.asarray(patch.centroid, dtype=float))
            k_v += 5e5
            k_axial += 1e6
            k_theta += 5e8

    if fastener_k_pts:
        ctr = np.mean([p for p, _ in fastener_k_pts], axis=0)
        # Угловая жёсткость группы метизов: Σ K_ser_i * ||r_i - c||²
        # плюс жёсткость пары «шуруп — край опирания» (одиночный шуруп даёт почти нулевую жёсткость!).
        for p, ks in fastener_k_pts:
            r2 = float(np.sum((p - ctr) ** 2))
            k_theta += ks * r2
        # При одиночном шурупе (r² = 0) без клея добавляем только малую контактную жёсткость торца.
        if k_theta < _DRY_CONTACT_K_THETA:
            k_theta += _DRY_CONTACT_K_THETA
        pos = tuple(float(v) for v in ctr)
    elif all_pts:
        pos = tuple(float(v) for v in np.mean(all_pts, axis=0))
    else:
        patch = find_contact_patch(solid_a, solid_b)
        if patch is not None:
            pos = patch.centroid
        else:
            la, ha = bbox(solid_a)
            lb, hb = bbox(solid_b)
            pos = tuple(0.25 * (la[i] + ha[i] + lb[i] + hb[i]) for i in range(3))

    if not conns:
        k_v = _UNDECLARED_TOUCH_K_V
        k_axial = 10_000.0
        k_theta = _UNDECLARED_TOUCH_K_THETA

    k_v = max(k_v, 100.0)
    k_axial = max(k_axial, 500.0)
    k_theta = max(k_theta, _DRY_CONTACT_K_THETA)
    return k_v, k_theta, k_axial, has_glue, len(fastener_k_pts), pos


def build_frame_model(
    project,
    *,
    built: dict | None = None,
    loads: Loads | None = None,
    overrides: dict[str, float] | None = None,
    proxy=None,
) -> FrameBuild:
    """Построить 3D-расчётную модель `PyNite.FEModel3D` по проекту Datum."""
    from Pynite import FEModel3D

    eff_overrides = overrides if overrides is not None else (proxy.values if proxy is not None else None)
    values = proxy.values if proxy is not None else project.params.resolve(eff_overrides)
    if built is None:
        built = project.build(overrides=eff_overrides)
    for name, res in built.items():
        if not res.ok:
            raise ValueError(f"деталь {name!r} не собралась — расчёт каркаса невозможен")

    raw_loads = loads or project.loads
    if raw_loads is None or not raw_loads.cases:
        raise ValueError("нет расчётных случаев нагружения (loads.yaml пуст или отсутствует)")
    if proxy is not None:
        read_names: set[str] = set()
        for res in built.values():
            read_names |= set(res.depends_on)
        read_names |= set(raw_loads.referenced_params())
        read_names |= set(connection_referenced_params(project.assembly.all_connections()))
        for pname in built:
            pdef = project.parts.get(pname)
            if pdef is not None and pdef.stock is not None:
                for dim_v in pdef.stock.dimensions.values():
                    if isinstance(dim_v, str) and dim_v in values:
                        read_names.add(dim_v)
        proxy.mark_read(k for k in read_names if k in values)
    resolved_loads = raw_loads.resolve(values)

    # Разрешаем все структурированные соединения из assembly.yaml.
    conns_by_pair: dict[tuple[str, str], list[Connection]] = {}
    for c in project.assembly.all_connections():
        rc = resolve_connection(c, values)
        if rc.part in built and rc.against in built:
            conns_by_pair.setdefault(_pair_key(rc.part, rc.against), []).append(rc)

    # Определяем опорные детали и их опорную грань.
    support_map: dict[str, tuple[str, str, float | None]] = {}
    for sup in resolved_loads.supports:
        for t in sup.targets:
            support_map[t] = (sup.face, sup.condition, float(sup.friction) if sup.friction is not None else None)

    # Определяем пары касающихся деталей, даже если соединения не объявлены явно.
    part_names = sorted(built)
    warnings: list[str] = []
    touch_pairs: set[tuple[str, str]] = set(conns_by_pair.keys())
    for i in range(len(part_names)):
        for j in range(i + 1, len(part_names)):
            a, b = part_names[i], part_names[j]
            pk = _pair_key(a, b)
            if pk in touch_pairs:
                continue
            if find_contact_patch(built[a].solid, built[b].solid, gap=1.0) is not None:
                touch_pairs.add(pk)
                warnings.append(
                    f"детали «{a}» и «{b}» соприкасаются, но соединение не объявлено в assembly.yaml (connections) — "
                    f"смоделировано условной податливой связью"
                )

    # Выбираем главную ось каждой детали:
    # для вертикальных опор, опирающихся на z_min и передающих нагрузку вверх, ось = Z (2);
    # для остальных деталей ось = направление наибольшего габарита!
    part_axes: dict[str, int] = {}
    part_mats: dict[str, WorkshopMaterial] = {}
    part_bboxes: dict[str, tuple[tuple[float, float, float], tuple[float, float, float]]] = {}
    for name in part_names:
        solid = built[name].solid
        lo, hi = bbox(solid)
        part_bboxes[name] = (lo, hi)
        ext = [hi[k] - lo[k] for k in range(3)]
        if name in support_map and support_map[name][0] in ("z_min", "z_max"):
            # Если опора поддерживает что-то выше себя (например стойка/ножка/тумба), ось = Z.
            part_axes[name] = 2
        else:
            part_axes[name] = int(np.argmax(ext))
        part_mats[name] = _material_for_part(project, name, values)
        if proxy is not None:
            if part_mats[name].code != "PROJECT_MAT":
                mat_prefix = f"MAT_{part_mats[name].code}_"
                mat_keys = (
                    "DENSITY", "E_L", "E_90", "G", "NU", "F_M", "F_C0", "F_T0",
                    "F_C90", "F_T90", "F_V", "K_DEF", "K_MOD_LONG", "K_MOD_SHORT",
                    "G_R", "F_VR",
                )
                proxy.mark_read(
                    f"{mat_prefix}{suf}" for suf in mat_keys if f"{mat_prefix}{suf}" in values
                )
            else:
                proxy.mark_read(
                    k for k in ("MAT_E", "MAT_DENSITY", "MAT_TENSILE_Z", "MAT_NU", "MAT_POISSON", "MAT_K_DEF")
                    if k in values
                )

    # Предварительно вычисляем точки стыков и жёсткости пар.
    pair_specs: dict[tuple[str, str], tuple[float, float, float, bool, int, tuple[float, float, float]]] = {}
    extra_coords: dict[str, list[float]] = {n: [] for n in part_names}
    for pk in sorted(touch_pairs):
        a, b = pk
        spec = _compute_joint_stiffness(
            conns_by_pair.get(pk, []), part_mats[a], part_mats[b], built[a].solid, built[b].solid
        )
        pair_specs[pk] = spec
        pos = spec[5]
        extra_coords[a].append(_project_point_onto_line(pos, *part_bboxes[a], part_axes[a]))
        extra_coords[b].append(_project_point_onto_line(pos, *part_bboxes[b], part_axes[b]))

    # Также добавляем координаты точечных/зонных нагрузок.
    for case in resolved_loads.cases:
        for entry in case.loads:
            if entry.target not in part_bboxes:
                continue
            lo, hi = part_bboxes[entry.target]
            ax = part_axes[entry.target]
            if entry.point is not None:
                extra_coords[entry.target].append(_project_point_onto_line(entry.point, lo, hi, ax))
            elif entry.region is not None:
                rmid = (
                    0.5 * (entry.region[0] + entry.region[3]),
                    0.5 * (entry.region[1] + entry.region[4]),
                    0.5 * (entry.region[2] + entry.region[5]),
                )
                extra_coords[entry.target].append(_project_point_onto_line(rmid, lo, hi, ax))

    model = FEModel3D()
    parts_info: dict[str, PartElement] = {}
    node_coords: dict[str, tuple[float, float, float]] = {}

    for idx_p, name in enumerate(part_names):
        solid = built[name].solid
        lo, hi = part_bboxes[name]
        ext = sorted((hi[k] - lo[k] for k in range(3)), reverse=True)
        role = "plate" if (ext[1] / max(ext[2], 1e-6) >= 4.0 and ext[0] / max(ext[1], 1e-6) < 3.0) else "member"
        ax = part_axes[name]
        mat = part_mats[name]
        sec = compute_section_props(solid, ax)
        mass_g = vol(solid) * mat.density * 1e-3  # мм³ * г/см³ * 10⁻³ = г

        m_mat_name = f"MAT_{idx_p}"
        model.add_material(m_mat_name, E=mat.E_L, G=mat.G, nu=mat.nu_LT, rho=0.0, fy=mat.f_m)
        m_sec_name = f"SEC_{idx_p}"
        model.add_section(m_sec_name, A=sec.area_mm2, Iy=sec.I_y, Iz=sec.I_z, J=sec.J)

        pts = _node_coords_for_part(
            solid, ax, extra_coords[name],
            is_support=(name in support_map),
            support_face=support_map[name][0] if name in support_map else "z_min",
        )
        p_nodes: list[str] = []
        for ni, pt in enumerate(pts):
            nid = f"P{idx_p}_N{ni}"
            model.add_node(nid, pt[0], pt[1], pt[2])
            p_nodes.append(nid)
            node_coords[nid] = pt

        p_members: list[str] = []
        for mi in range(len(p_nodes) - 1):
            mid = f"P{idx_p}_M{mi}"
            model.add_member(mid, p_nodes[mi], p_nodes[mi + 1], m_mat_name, m_sec_name)
            p_members.append(mid)

        # Опорные узлы детали.
        sup_nodes: list[str] = []
        if name in support_map:
            face, cond, mu = support_map[name]
            # Берём крайний узел, ближайший к опорной грани.
            if face == "z_min":
                target_n = min(p_nodes, key=lambda n: node_coords[n][2])
            elif face == "z_max":
                target_n = max(p_nodes, key=lambda n: node_coords[n][2])
            elif face == "x_min":
                target_n = min(p_nodes, key=lambda n: node_coords[n][0])
            elif face == "x_max":
                target_n = max(p_nodes, key=lambda n: node_coords[n][0])
            elif face == "y_min":
                target_n = min(p_nodes, key=lambda n: node_coords[n][1])
            else:
                target_n = max(p_nodes, key=lambda n: node_coords[n][1])
            sup_nodes.append(target_n)
            if cond == "fixed":
                model.def_support(target_n, True, True, True, True, True, True)
            else:
                # pinned или resting_friction: опора держит поступательные DX, DY, DZ,
                # а от поворота в плоскости рамы свободна (вращение вокруг оси Z фиксируем от жёсткого кручения).
                model.def_support(target_n, True, True, True, False, False, True)

        parts_info[name] = PartElement(
            name=name, role=role, material=mat, long_axis=ax,
            span_mm=float(hi[ax] - lo[ax]),
            width_mm=sec.width_mm, thickness_mm=sec.thickness_mm,
            bbox_lo=lo, bbox_hi=hi, mass_g=mass_g, section=sec,
            member_names=tuple(p_members), node_names=tuple(p_nodes),
            support_nodes=tuple(sup_nodes),
            grain_dir=(
                project.parts[name].stock.grain_dir
                if project.parts[name].stock is not None else "auto"
            ),
        )

    # Строим упругие узловые связи между парами соединённых деталей.
    links: list[JointLink] = []
    for li, pk in enumerate(sorted(touch_pairs)):
        a, b = pk
        k_v, k_theta, k_axial, has_glue, n_fast, pos = pair_specs[pk]
        pos_arr = np.asarray(pos, dtype=float)
        na = min(parts_info[a].node_names, key=lambda n: float(np.linalg.norm(np.asarray(node_coords[n]) - pos_arr)))
        nb = min(parts_info[b].node_names, key=lambda n: float(np.linalg.norm(np.asarray(node_coords[n]) - pos_arr)))

        pa = np.asarray(node_coords[na], dtype=float)
        pb = np.asarray(node_coords[nb], dtype=float)
        dist = float(np.linalg.norm(pb - pa))

        # Если узлы двух деталей совпали в одной точке, сдвигаем конец связки на 1 мм,
        # чтобы элемент-связка имел ненулевую длину `L_link` и точную жёсткость `EI / L_link = k_theta`.
        nb_link = nb
        if dist < 1e-3:
            model.nodes[nb].Z += _LINK_LENGTH_MM
            node_coords[nb] = (model.nodes[nb].X, model.nodes[nb].Y, model.nodes[nb].Z)
            dist = _LINK_LENGTH_MM

        # Эквивалентный стержень-связка длиной `dist` с заданной угловой жёсткостью `k_theta`
        # (в изгибе: M/θ = E·I / L = k_theta → E·I = k_theta · L; осевая: E·A / L = k_axial).
        # Берём E_link = 1000 МПа, G_link = 500 МПа для хорошей обусловленности матрицы.
        E_link = 1000.0
        G_link = 500.0
        I_link = max(k_theta * dist / E_link, 1e-2)
        A_link = max(k_axial * dist / E_link, 1.0)
        J_link = max(k_theta * dist / G_link, 1e-2)
        # Ограничиваем сверху, чтобы матрица не теряла обусловленность на жёстких клеевых стыках.
        I_link = min(I_link, 1e10)
        A_link = min(A_link, 1e9)
        J_link = min(J_link, 1e10)

        lmat = f"LMAT_{li}"
        lsec = f"LSEC_{li}"
        lmem = f"LINK_{li}"
        model.add_material(lmat, E=E_link, G=G_link, nu=0.3, rho=0.0)
        model.add_section(lsec, A=A_link, Iy=I_link, Iz=I_link, J=J_link)
        model.add_member(lmem, na, nb_link, lmat, lsec)

        links.append(JointLink(
            id=f"{a}↔{b}",
            part_a=a,
            part_b=b,
            member_name=lmem,
            node_a=na,
            node_b=nb_link,
            position=pos,
            k_v_n_mm=k_v,
            k_theta_nmm_rad=k_theta,
            k_axial_n_mm=k_axial,
            connections=tuple(conns_by_pair.get(pk, ())),
            has_glue=has_glue,
            n_fasteners=n_fast,
        ))

    # Прикладываем все расчётные случаи нагружения из loads.yaml.
    applied_forces: dict[str, np.ndarray] = {}
    for case in resolved_loads.cases:
        total_f = np.zeros(3, dtype=float)
        for entry in case.loads:
            pe = parts_info[entry.target]
            dvec = np.asarray(direction_vector(entry.direction), dtype=float)
            if entry.distribution == "body_gravity":
                force_mag = pe.mass_g * 9.80665e-3  # г → Н
            else:
                force_mag = float(entry.force_n)
            fvec = dvec * force_mag
            total_f += fvec

            if entry.distribution in ("uniform", "body_gravity"):
                # Точная равномерно распределённая нагрузка вдоль сегментов детали (`add_member_dist_load`, Н/мм):
                # в отличие от сосредоточенных узловых сил не занижает прогиб (5/384) и опорные моменты!
                total_len = sum(model.members[mname].L() for mname in pe.member_names)
                if total_len > 1e-6 and pe.member_names:
                    for mname in pe.member_names:
                        for comp, dir_key in zip(fvec, ("FX", "FY", "FZ")):
                            w_val = float(comp / total_len)
                            if abs(w_val) > 1e-12:
                                model.add_member_dist_load(mname, dir_key, w_val, w_val, case=case.id)
                else:
                    frac = 1.0 / max(len(pe.node_names), 1)
                    for nid in pe.node_names:
                        for comp, dir_key in zip(fvec, ("FX", "FY", "FZ")):
                            if abs(comp * frac) > 1e-12:
                                model.add_node_load(nid, dir_key, float(comp * frac), case=case.id)
            else:
                # patch или point: прикладываем к ближайшему узлу детали.
                if entry.point is not None:
                    ref = np.asarray(entry.point, dtype=float)
                elif entry.region is not None:
                    ref = np.array([
                        0.5 * (entry.region[0] + entry.region[3]),
                        0.5 * (entry.region[1] + entry.region[4]),
                        0.5 * (entry.region[2] + entry.region[5]),
                    ], dtype=float)
                else:
                    ref = np.array([0.5 * (pe.bbox_lo[k] + pe.bbox_hi[k]) for k in range(3)], dtype=float)
                target_n = min(pe.node_names, key=lambda n: float(np.linalg.norm(np.asarray(node_coords[n]) - ref)))
                for comp, dir_key in zip(fvec, ("FX", "FY", "FZ")):
                    if abs(comp) > 1e-12:
                        model.add_node_load(target_n, dir_key, float(comp), case=case.id)

        applied_forces[case.id] = total_f
        model.add_load_combo(case.id, {case.id: 1.0})

    support_nodes_meta: dict[str, list[tuple[str, str, float | None]]] = {}
    for name, pe in parts_info.items():
        if name in support_map:
            _face, cond, mu = support_map[name]
            support_nodes_meta[name] = [(nid, cond, mu) for nid in pe.support_nodes]

    return FrameBuild(
        model=model,
        parts=parts_info,
        links=links,
        loads=resolved_loads,
        applied_forces=applied_forces,
        support_nodes=support_nodes_meta,
        warnings=warnings,
    )
