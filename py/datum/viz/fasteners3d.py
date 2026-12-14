"""Процедурная 3D-генерация крепежа, маркеров сверления и клеевых швов для 3D-инструкции.

Все меши строятся компактно (100–250 треугольников на метиз) и пакуются вместе
с деталями проекта в единый многоузловой GLB (`build_guide_glb`), где каждый
узел несёт метаданные `extras` для пофазовой анимации и режима X-Ray.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from datum.checks.joints import find_contact_patch
from datum.doc.connections import FASTENER_KINDS, axis_vector, resolve_connection
from datum.doc.materials import ADHESIVE_CATALOG
from datum.geom import bbox, man, vertices_faces
from datum.io.glb import nodes_to_glb

__all__ = [
    "screw_mesh",
    "bolt_and_nut_meshes",
    "dowel_mesh",
    "drill_ghost_mesh",
    "glue_meshes",
    "build_guide_glb",
]


def _orthonormal_frame(axis: tuple[float, float, float]) -> np.ndarray:
    """Матрица R (3×3), чья 3-я колонка (+Z) совмещена с `axis`."""
    z = np.asarray(axis, dtype=float)
    z = z / max(float(np.linalg.norm(z)), 1e-12)
    ref = np.array([1.0, 0.0, 0.0]) if abs(z[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
    x = np.cross(ref, z)
    x = x / np.linalg.norm(x)
    y = np.cross(z, x)
    return np.column_stack([x, y, z])


def _lathe_mesh(profile: list[tuple[float, float]], segments: int = 12) -> tuple[np.ndarray, np.ndarray]:
    """Тело вращения вокруг +Z по профилю [(r_0, z_0), (r_1, z_1), …]."""
    angles = np.linspace(0.0, 2.0 * math.pi, segments, endpoint=False)
    ca, sa = np.cos(angles), np.sin(angles)
    verts: list[list[float]] = []
    faces: list[list[int]] = []

    rings: list[list[int]] = []
    for r, z in profile:
        if r <= 1e-6:
            idx = len(verts)
            verts.append([0.0, 0.0, float(z)])
            rings.append([idx])
        else:
            ring = []
            for c, s in zip(ca, sa):
                ring.append(len(verts))
                verts.append([float(r * c), float(r * s), float(z)])
            rings.append(ring)

    for ri in range(len(rings) - 1):
        a, b = rings[ri], rings[ri + 1]
        if len(a) == 1 and len(b) == 1:
            continue
        if len(a) == 1:
            c0 = a[0]
            for k in range(segments):
                faces.append([c0, b[(k + 1) % segments], b[k]])
        elif len(b) == 1:
            c1 = b[0]
            for k in range(segments):
                faces.append([a[k], a[(k + 1) % segments], c1])
        else:
            for k in range(segments):
                kn = (k + 1) % segments
                faces.append([a[k], a[kn], b[kn]])
                faces.append([a[k], b[kn], b[k]])

    return np.asarray(verts, dtype=np.float32), np.asarray(faces, dtype=np.int32)


def _merge_meshes(parts: list[tuple[np.ndarray, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
    all_v, all_f = [], []
    off = 0
    for v, f in parts:
        if len(v) == 0 or len(f) == 0:
            continue
        all_v.append(np.asarray(v, dtype=np.float32))
        all_f.append(np.asarray(f, dtype=np.int32) + off)
        off += len(v)
    if not all_v:
        return np.zeros((0, 3), dtype=np.float32), np.zeros((0, 3), dtype=np.int32)
    return np.vstack(all_v), np.vstack(all_f)


def _box_mesh(x0: float, x1: float, y0: float, y1: float, z0: float, z1: float) -> tuple[np.ndarray, np.ndarray]:
    v = np.array([
        [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
        [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ], dtype=np.float32)
    f = np.array([
        [0, 2, 1], [0, 3, 2],
        [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4],
        [2, 3, 7], [2, 7, 6],
        [1, 2, 6], [1, 6, 5],
        [3, 0, 4], [3, 4, 7],
    ], dtype=np.int32)
    return v, f


def _place_mesh(
    verts: np.ndarray,
    faces: np.ndarray,
    position: tuple[float, float, float],
    axis: tuple[float, float, float],
) -> tuple[np.ndarray, np.ndarray]:
    R = _orthonormal_frame(axis)
    pos = np.asarray(position, dtype=np.float32)
    placed = (verts.astype(float) @ R.T).astype(np.float32) + pos
    return placed, faces


def screw_mesh(
    *,
    d_outer_mm: float,
    length_mm: float,
    head: str = "countersunk",
    head_d_mm: float | None = None,
    position: tuple[float, float, float] = (0.0, 0.0, 0.0),
    axis: tuple[float, float, float] = (0.0, 0.0, -1.0),
) -> tuple[np.ndarray, np.ndarray]:
    """Процедурный меш шурупа/конфирмата с головкой, крестовым шлицем (видным при вращении) и резьбой."""
    r = d_outer_mm * 0.5
    rh = (head_d_mm * 0.5) if head_d_mm else (d_outer_mm * 1.0)
    L = float(length_mm)

    if head == "countersunk":
        head_h = max(0.8, rh - r)
        profile = [(0.0, 0.0), (rh, 0.0), (rh, 0.25), (r, head_h)]
    elif head == "hex":
        head_h = max(1.5, d_outer_mm * 0.65)
        profile = [(0.0, -head_h), (rh, -head_h), (rh, 0.0), (r, 0.0)]
    else:  # pan / wafer
        head_h = max(1.2, d_outer_mm * 0.55)
        profile = [(0.0, -head_h), (rh * 0.85, -head_h), (rh, -head_h * 0.3), (rh, 0.0), (r, 0.0)]

    # Гладкая шейка + условные гребни резьбы вдоль резьбовой части + остриё.
    thread_start = max(profile[-1][1] + 1.0, L * 0.28)
    tip_start = max(thread_start + 1.0, L - d_outer_mm * 1.1)
    profile.append((r * 0.92, thread_start))
    n_ridges = min(6, max(3, int((tip_start - thread_start) / max(d_outer_mm * 0.6, 1.5))))
    zs = np.linspace(thread_start, tip_start, n_ridges * 2 + 1)
    for idx, z in enumerate(zs):
        rad = r * 1.06 if (idx % 2 == 1) else r * 0.78
        profile.append((rad, float(z)))
    profile.append((0.0, L))

    seg = 6 if head == "hex" else 10
    body_v, body_f = _lathe_mesh(profile, segments=seg)

    # Крестовый шлиц поверх головки (выступает на 0.25 мм — чётко виден при вращении!).
    z_top = profile[0][1]
    slot_w = max(0.45, rh * 0.22)
    slot_l = rh * 0.72
    s1 = _box_mesh(-slot_l, slot_l, -slot_w * 0.5, slot_w * 0.5, z_top - 0.25, z_top + 0.1)
    s2 = _box_mesh(-slot_w * 0.5, slot_w * 0.5, -slot_l, slot_l, z_top - 0.25, z_top + 0.1)
    verts, faces = _merge_meshes([(body_v, body_f), s1, s2])
    return _place_mesh(verts, faces, position, axis)


def bolt_and_nut_meshes(
    *,
    d_outer_mm: float,
    length_mm: float,
    head_d_mm: float | None = None,
    position: tuple[float, float, float] = (0.0, 0.0, 0.0),
    axis: tuple[float, float, float] = (0.0, 0.0, -1.0),
) -> tuple[tuple[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]:
    """Болт (заходит по `+axis`) и ответная гайка+шайба (накручивается по `-axis`)."""
    r = d_outer_mm * 0.5
    rh = (head_d_mm * 0.5) if head_d_mm else (d_outer_mm * 0.9)
    hh = max(2.0, d_outer_mm * 0.7)
    L = float(length_mm)

    bolt_v, bolt_f = _lathe_mesh(
        [(0.0, -hh), (rh, -hh), (rh, 0.0), (r, 0.0), (r, L), (0.0, L)], segments=6
    )
    nut_z1 = max(2.0, L - d_outer_mm * 0.3)
    nut_z0 = max(1.0, nut_z1 - d_outer_mm * 0.8)
    wash_z0 = max(0.5, nut_z0 - 1.2)
    nut_v, nut_f = _lathe_mesh(
        [(0.0, wash_z0), (rh * 1.15, wash_z0), (rh * 1.15, nut_z0),
         (rh, nut_z0), (rh, nut_z1), (0.0, nut_z1)], segments=6
    )
    return _place_mesh(bolt_v, bolt_f, position, axis), _place_mesh(nut_v, nut_f, position, axis)


def dowel_mesh(
    *,
    d_outer_mm: float,
    length_mm: float,
    position: tuple[float, float, float] = (0.0, 0.0, 0.0),
    axis: tuple[float, float, float] = (0.0, 0.0, -1.0),
) -> tuple[np.ndarray, np.ndarray]:
    """Деревянный шкант с фасками на торцах."""
    r = d_outer_mm * 0.5
    ch = min(1.2, r * 0.35)
    L = float(length_mm)
    v, f = _lathe_mesh(
        [(0.0, 0.0), (r - ch, 0.0), (r, ch), (r, L - ch), (r - ch, L), (0.0, L)],
        segments=12,
    )
    return _place_mesh(v, f, position, axis)


def drill_ghost_mesh(
    *,
    pilot_d_mm: float,
    depth_mm: float,
    position: tuple[float, float, float] = (0.0, 0.0, 0.0),
    axis: tuple[float, float, float] = (0.0, 0.0, -1.0),
) -> tuple[np.ndarray, np.ndarray]:
    """Полупрозрачный маркер оси и глубины сверления (с кольцом-ограничителем глубины)."""
    r = pilot_d_mm * 0.5
    L = float(depth_mm)
    collar_r = max(r * 2.1, r + 2.0)
    v, f = _lathe_mesh(
        [(0.0, -4.0), (collar_r, -4.0), (collar_r, -1.5), (r, -1.5), (r, L - r), (0.0, L)],
        segments=10,
    )
    return _place_mesh(v, f, position, axis)


def _tube_along_polyline(points_3d: np.ndarray, radius: float, seg: int = 6) -> tuple[np.ndarray, np.ndarray]:
    """Трубчатый 3D-валик клея вдоль упорядоченной ломаной (последовательные треугольники для `drawRange`)."""
    pts = np.asarray(points_3d, dtype=float)
    if len(pts) < 2:
        return np.zeros((0, 3), dtype=np.float32), np.zeros((0, 3), dtype=np.int32)
    angles = np.linspace(0.0, 2.0 * math.pi, seg, endpoint=False)
    ca, sa = np.cos(angles), np.sin(angles)

    verts: list[list[float]] = []
    faces: list[list[int]] = []
    for i, p in enumerate(pts):
        if i == 0:
            t = pts[1] - pts[0]
        elif i == len(pts) - 1:
            t = pts[-1] - pts[-2]
        else:
            t = pts[i + 1] - pts[i - 1]
        tn = float(np.linalg.norm(t))
        t = t / tn if tn > 1e-9 else np.array([1.0, 0.0, 0.0])
        R = _orthonormal_frame(tuple(t))
        for c, s in zip(ca, sa):
            off = R[:, 0] * (radius * c) + R[:, 1] * (radius * s)
            verts.append((p + off).tolist())

    for i in range(len(pts) - 1):
        base0 = i * seg
        base1 = (i + 1) * seg
        for k in range(seg):
            kn = (k + 1) % seg
            faces.append([base0 + k, base0 + kn, base1 + kn])
            faces.append([base0 + k, base1 + kn, base1 + k])
    return np.asarray(verts, dtype=np.float32), np.asarray(faces, dtype=np.int32)


def glue_meshes(
    part_solid,
    against_solid,
    *,
    pattern: str = "zig_zag",
    bead_radius_mm: float = 1.6,
) -> tuple[tuple[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray], dict]:
    """Построить (накладку зоны клея, 3D-валик клея по узору, метаданные площади/расхода) по пятну контакта."""
    patch = find_contact_patch(part_solid, against_solid, gap=1.0)
    if patch is None:
        empty = (np.zeros((0, 3), dtype=np.float32), np.zeros((0, 3), dtype=np.int32))
        return empty, empty, {"area_mm2": 0.0, "centroid": [0.0, 0.0, 0.0]}

    ax = patch.plane_axis
    sign = patch.normal[ax]
    c_off = patch.plane_coord + sign * 0.20

    def to_3d(u: float, v: float, offset_extra: float = 0.0) -> list[float]:
        c = c_off + sign * offset_extra
        if ax == 0:
            return [c, u, v]
        if ax == 1:
            return [u, c, v]
        return [u, v, c]

    minu, minv, maxu, maxv = patch.polygon.bounds
    pad_u = min(6.0, (maxu - minu) * 0.15)
    pad_v = min(6.0, (maxv - minv) * 0.15)
    u0, u1 = minu + pad_u, maxu - pad_u
    v0, v1 = minv + pad_v, maxv - pad_v
    if u1 <= u0:
        u0, u1 = minu, maxu
    if v1 <= v0:
        v0, v1 = minv, maxv

    # 1. Полупрозрачная накладка зоны нанесения клея (плоский прямоугольник/квад).
    pad_v3 = np.array([
        to_3d(minu, minv, 0.0),
        to_3d(maxu, minv, 0.0),
        to_3d(maxu, maxv, 0.0),
        to_3d(minu, maxv, 0.0),
    ], dtype=np.float32)
    pad_f = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)

    # 2. 3D-валик клея по узору `zig_zag | perimeter | full_spread | dots`.
    bead_r = min(bead_radius_mm, max(0.8, min(maxu - minu, maxv - minv) * 0.08))
    if pattern == "perimeter":
        poly = [
            to_3d(u0, v0, bead_r), to_3d(u1, v0, bead_r),
            to_3d(u1, v1, bead_r), to_3d(u0, v1, bead_r), to_3d(u0, v0, bead_r),
        ]
        bead = _tube_along_polyline(np.asarray(poly), bead_r)
    elif pattern == "dots":
        dots = []
        nu = max(2, min(5, int((u1 - u0) / 35.0) + 1))
        nv = max(2, min(5, int((v1 - v0) / 35.0) + 1))
        for uu in np.linspace(u0, u1, nu):
            for vv in np.linspace(v0, v1, nv):
                p3 = to_3d(float(uu), float(vv), bead_r * 0.8)
                dv, df = _lathe_mesh(
                    [(0.0, -bead_r), (bead_r * 1.4, -bead_r * 0.3), (bead_r * 1.4, bead_r * 0.3), (0.0, bead_r)],
                    segments=8,
                )
                dots.append(_place_mesh(dv, df, tuple(p3), patch.normal))
        bead = _merge_meshes(dots)
    else:  # zig_zag / full_spread
        n_zags = max(4, min(14, int(max(u1 - u0, v1 - v0) / 22.0) + 2))
        pts = []
        if (u1 - u0) >= (v1 - v0):
            for i, uu in enumerate(np.linspace(u0, u1, n_zags)):
                vv = v0 if (i % 2 == 0) else v1
                pts.append(to_3d(float(uu), float(vv), bead_r))
        else:
            for i, vv in enumerate(np.linspace(v0, v1, n_zags)):
                uu = u0 if (i % 2 == 0) else u1
                pts.append(to_3d(float(uu), float(vv), bead_r))
        bead = _tube_along_polyline(np.asarray(pts), bead_r)

    return (pad_v3, pad_f), bead, {
        "area_mm2": round(patch.area_mm2, 1),
        "centroid": [round(c, 2) for c in patch.centroid],
        "normal": [round(n, 3) for n in patch.normal],
    }


def build_guide_glb(project, built: dict, sku_map) -> tuple[bytes, dict]:
    """Собрать единый компактный GLB всей сборки (детали + шурупы + болты + шканты + свёрла + клей)
    и JSON-спецификацию узлов/таймлайнов для интерактивного 3D-плеера."""
    values = project.params.resolve()
    scene_nodes: list[dict] = []
    step_index_by_part = {
        name: idx for idx, name in enumerate(
            (n for n in project.assembly.order if n in built and built[n].ok), start=1
        )
    }

    # 1. Все 3D-детали проекта (окрашены в свой цвет SKU_PALETTE, с сохранением natural_color).
    parts_meta: list[dict] = []
    for name in sorted(built):
        if not built[name].ok:
            continue
        solid = built[name].solid
        pdef = project.parts[name]
        verts, faces = vertices_faces(man(solid))
        sku = sku_map.by_part.get(name)
        sku_code = sku.code if sku else ""
        sku_color = sku.color if sku else pdef.color
        lo, hi = bbox(solid)
        node_name = f"part::{name}"
        step_idx = step_index_by_part.get(name, 0)
        scene_nodes.append({
            "name": node_name,
            "verts": verts,
            "faces": faces,
            "color": sku_color,
            "opacity": 1.0,
            "metallic": 0.45 if (pdef.stock and pdef.stock.kind == "metal") else 0.0,
            "roughness": 0.42 if (pdef.stock and pdef.stock.kind == "metal") else 0.78,
            "extras": {
                "node_id": node_name,
                "role": "part",
                "part": name,
                "sku_code": sku_code,
                "sku_color": sku_color,
                "natural_color": pdef.color,
                "step": step_idx,
                "material": pdef.stock.material if pdef.stock else "",
                "on_site": pdef.stock.on_site if pdef.stock else "",
            },
        })
        parts_meta.append({
            "name": name,
            "node": node_name,
            "step": step_idx,
            "sku_code": sku_code,
            "sku_color": sku_color,
            "natural_color": pdef.color,
            "material": pdef.stock.material if pdef.stock else "",
            "profile": pdef.stock.profile if pdef.stock else "",
            "on_site": pdef.stock.on_site if pdef.stock else "",
            "bbox": [list(lo), list(hi)],
        })

    # 2. Все структурированные соединения (крепежи, маркеры сверления, клеевые швы).
    connections_meta: list[dict] = []
    for part_name in project.assembly.order:
        if part_name not in built or not built[part_name].ok:
            continue
        step = project.assembly.steps.get(part_name)
        if step is None or not step.connections:
            continue
        step_idx = step_index_by_part[part_name]
        for raw_conn in step.connections:
            conn = resolve_connection(raw_conn, values)
            if conn.kind in FASTENER_KINDS and conn.fastener is not None:
                fspec = conn.fastener
                av = axis_vector(conn.axis) if conn.axis is not None else (0.0, 0.0, -1.0)
                f_nodes: list[str] = []
                nut_nodes: list[str] = []
                drill_nodes: list[str] = []
                f_color = "#c99e67" if conn.kind == "dowel" else "#333942"
                is_metal = conn.kind != "dowel"

                for pi, pos in enumerate(conn.positions):
                    pt = (float(pos[0]), float(pos[1]), float(pos[2]))
                    n_name = f"fastener::s{step_idx}::{conn.id}::{pi}"
                    if conn.kind == "bolt":
                        (bv, bf), (nv, nf) = bolt_and_nut_meshes(
                            d_outer_mm=float(fspec.d_outer_mm),
                            length_mm=float(fspec.length_mm),
                            head_d_mm=float(fspec.head_d_mm) if fspec.head_d_mm else None,
                            position=pt, axis=av,
                        )
                        scene_nodes.append({
                            "name": n_name, "verts": bv, "faces": bf,
                            "color": f_color, "metallic": 0.75, "roughness": 0.32,
                            "extras": {"role": "fastener", "kind": "bolt", "step": step_idx,
                                       "conn_id": conn.id, "label": fspec.label},
                        })
                        nn_name = f"nut::s{step_idx}::{conn.id}::{pi}"
                        scene_nodes.append({
                            "name": nn_name, "verts": nv, "faces": nf,
                            "color": "#525b66", "metallic": 0.75, "roughness": 0.35,
                            "extras": {"role": "nut", "kind": "bolt_nut", "step": step_idx,
                                       "conn_id": conn.id, "label": f"Гайка и шайба ({fspec.label})"},
                        })
                        nut_nodes.append(nn_name)
                    elif conn.kind == "dowel":
                        dv, df = dowel_mesh(
                            d_outer_mm=float(fspec.d_outer_mm),
                            length_mm=float(fspec.length_mm),
                            position=pt, axis=av,
                        )
                        scene_nodes.append({
                            "name": n_name, "verts": dv, "faces": df,
                            "color": f_color, "metallic": 0.0, "roughness": 0.82,
                            "extras": {"role": "fastener", "kind": "dowel", "step": step_idx,
                                       "conn_id": conn.id, "label": fspec.label},
                        })
                    else:
                        sv, sf = screw_mesh(
                            d_outer_mm=float(fspec.d_outer_mm),
                            length_mm=float(fspec.length_mm),
                            head=fspec.head,
                            head_d_mm=float(fspec.head_d_mm) if fspec.head_d_mm else None,
                            position=pt, axis=av,
                        )
                        scene_nodes.append({
                            "name": n_name, "verts": sv, "faces": sf,
                            "color": f_color, "metallic": 0.7 if is_metal else 0.0,
                            "roughness": 0.35 if is_metal else 0.8,
                            "extras": {"role": "fastener", "kind": conn.kind, "step": step_idx,
                                       "conn_id": conn.id, "label": fspec.label},
                        })
                    f_nodes.append(n_name)

                    if fspec.pilot_d_mm is not None:
                        dn_name = f"drill::s{step_idx}::{conn.id}::{pi}"
                        dr_v, dr_f = drill_ghost_mesh(
                            pilot_d_mm=float(fspec.pilot_d_mm),
                            depth_mm=float(fspec.length_mm) * 0.9,
                            position=pt, axis=av,
                        )
                        scene_nodes.append({
                            "name": dn_name, "verts": dr_v, "faces": dr_f,
                            "color": "#38bdf8", "opacity": 0.48, "metallic": 0.1,
                            "roughness": 0.35, "double_sided": True,
                            "extras": {
                                "role": "drill", "step": step_idx, "conn_id": conn.id,
                                "label": f"Сверло Ø{float(fspec.pilot_d_mm):g} × {float(fspec.length_mm) * 0.9:.0f} мм",
                            },
                        })
                        drill_nodes.append(dn_name)

                connections_meta.append({
                    "id": conn.id,
                    "step": step_idx,
                    "part": part_name,
                    "against": conn.against,
                    "kind": conn.kind,
                    "label": fspec.label,
                    "axis": list(av),
                    "length_mm": float(fspec.length_mm),
                    "d_outer_mm": float(fspec.d_outer_mm),
                    "pilot_d_mm": float(fspec.pilot_d_mm) if fspec.pilot_d_mm is not None else None,
                    "clearance_d_mm": float(fspec.clearance_d_mm) if fspec.clearance_d_mm is not None else None,
                    "positions": [list(p) for p in conn.positions],
                    "fastener_nodes": f_nodes,
                    "nut_nodes": nut_nodes,
                    "drill_nodes": drill_nodes,
                    "threaded": conn.kind in ("screw", "confirmate", "bolt"),
                })

            elif conn.kind == "glue" and conn.glue is not None and conn.against in built and built[conn.against].ok:
                (pad_v, pad_f), (bead_v, bead_f), gmeta = glue_meshes(
                    built[part_name].solid, built[conn.against].solid, pattern=conn.glue.pattern
                )
                adh = ADHESIVE_CATALOG.get(conn.glue.adhesive.upper())
                bead_color = "#fdfcf7" if conn.glue.adhesive.upper() == "PVA_D3" else "#e3a83b"
                pad_node = f"glue_pad::s{step_idx}::{conn.id}"
                bead_node = f"glue_bead::s{step_idx}::{conn.id}"
                if len(pad_v):
                    scene_nodes.append({
                        "name": pad_node, "verts": pad_v, "faces": pad_f,
                        "color": "#38bdf8", "opacity": 0.35, "double_sided": True,
                        "extras": {"role": "glue_pad", "step": step_idx, "conn_id": conn.id},
                    })
                if len(bead_v):
                    scene_nodes.append({
                        "name": bead_node, "verts": bead_v, "faces": bead_f,
                        "color": bead_color, "roughness": 0.25, "metallic": 0.0,
                        "extras": {"role": "glue_bead", "step": step_idx, "conn_id": conn.id,
                                   "label": conn.hardware_label},
                    })
                cov = float(conn.glue.coverage_g_m2 or (adh.coverage_g_m2 if adh else 180.0))
                grams = round(gmeta["area_mm2"] * 1e-6 * cov, 1)
                connections_meta.append({
                    "id": conn.id,
                    "step": step_idx,
                    "part": part_name,
                    "against": conn.against,
                    "kind": "glue",
                    "adhesive": conn.glue.adhesive,
                    "pattern": conn.glue.pattern,
                    "label": conn.hardware_label,
                    "area_mm2": gmeta["area_mm2"],
                    "glue_grams": grams,
                    "pad_node": pad_node if len(pad_v) else "",
                    "bead_node": bead_node if len(bead_v) else "",
                })

    glb_bytes = nodes_to_glb(scene_nodes, root_name=project.name)
    return glb_bytes, {
        "parts": parts_meta,
        "connections": connections_meta,
        "sku": sku_map.as_dict(),
    }
