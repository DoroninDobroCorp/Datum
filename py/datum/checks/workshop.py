"""Проверки мастерской: сверка заготовки `Stock` с 3D-телом, доступ инструмента и соосность отверстий."""

from __future__ import annotations

import math
import time
from typing import Iterable

import numpy as np

from datum.checks.result import CheckResult
from datum.doc.connections import axis_vector
from datum.geom import Solid, cyl_z, inter_vol, man, move, ray_hit, rotate, to_trimesh

__all__ = ["stock_matches_geometry", "tool_access", "hole_alignment"]


def _mk(id_: str, title: str, status: str, message: str, **kw) -> CheckResult:
    return CheckResult(id=id_, title=title, group="workshop", status=status, message=message, **kw)


def _positive(val: float, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val <= 0:
        raise ValueError(f"{name} должно быть положительным числом, получено {val!r}")
    return float(val)


def _obb_extents_sorted(solid: Solid) -> tuple[float, float, float]:
    """Три габарита ориентированного параллелепипеда (OBB) по убыванию, мм."""
    mesh = to_trimesh(man(solid))
    ext = sorted((float(v) for v in mesh.bounding_box_oriented.extents), reverse=True)
    return (ext[0], ext[1], ext[2])


def _expected_stock_envelope(dimensions: dict[str, float]) -> tuple[float, float, float]:
    """Преобразовать словарь размеров `Stock.dimensions` в 3 габарита заготовки по убыванию.

    Учитывает профили:
      * доска / лист / брусок: `длина`, `ширина`, `толщина` → три размера;
      * уголок: `длина`, `полка`, `толщина` → габарит `(длина, полка, полка)`;
      * уголок неравнополочный: `длина`, `полка_а`, `полка_б`, `толщина` → `(длина, полка_а, полка_б)`;
      * труба / пруток круглый: `длина`, `диаметр` (и опц. `стенка`/`толщина`) → `(длина, диаметр, диаметр)`;
      * профильная труба квадратная: `длина`, `сторона`, `стенка` → `(длина, сторона, сторона)`.
    """
    norm = {k.strip().lower(): float(v) for k, v in dimensions.items()}
    for k, v in norm.items():
        if not math.isfinite(v) or v <= 0:
            raise ValueError(f"размер заготовки {k!r} должен быть > 0, получено {v!r}")

    if "полка" in norm and "длина" in norm:
        dims = [norm["длина"], norm["полка"], norm["полка"]]
    elif "диаметр" in norm and "длина" in norm:
        dims = [norm["длина"], norm["диаметр"], norm["диаметр"]]
    elif "сторона" in norm and "длина" in norm:
        dims = [norm["длина"], norm["сторона"], norm["сторона"]]
    elif "полка_а" in norm and "полка_б" in norm and "длина" in norm:
        dims = [norm["длина"], norm["полка_а"], norm["полка_б"]]
    else:
        # Для труб/профилей с `стенка` убираем `стенка` из внешних габаритов, если есть 3+ других размера.
        vals = [v for k, v in norm.items() if not (k == "стенка" and len(norm) >= 4)]
        if len(vals) == 1:
            dims = [vals[0], vals[0], vals[0]]
        elif len(vals) == 2:
            dims = [vals[0], vals[1], vals[1]]
        else:
            dims = sorted(vals, reverse=True)[:3]
    dims_sorted = sorted(dims, reverse=True)
    return (dims_sorted[0], dims_sorted[1], dims_sorted[2])


def stock_matches_geometry(
    *,
    part: Solid,
    dimensions: dict[str, float],
    operation: str = "",
    tolerance_mm: float = 1.0,
    allow_waste_mm: float = 15.0,
    name: str = "",
) -> CheckResult:
    """Сверка ориентированного габарита (OBB) 3D-тела с размерами заготовки `Stock`."""
    t0 = time.perf_counter()
    tol = _positive(tolerance_mm, "tolerance_mm")
    waste = _positive(allow_waste_mm, "allow_waste_mm")
    if not isinstance(dimensions, dict) or not dimensions:
        raise ValueError("dimensions должен быть непустым словарём размеров заготовки")

    label = name or part.name or "деталь"
    geom_dims = _obb_extents_sorted(part)
    stock_dims = _expected_stock_envelope(dimensions)

    oversize = [g - s for g, s in zip(geom_dims, stock_dims)]
    undersize = [s - g for g, s in zip(geom_dims, stock_dims)]
    max_over = max(oversize)
    max_under = max(undersize)

    g_txt = "×".join(f"{v:.1f}" for v in geom_dims)
    s_txt = "×".join(f"{v:.1f}" for v in stock_dims)
    inputs = (part.name,) if part.name else ()
    ms = (time.perf_counter() - t0) * 1000

    if max_over > tol:
        return _mk(
            f"{label}.заготовка", "Совпадение 3D-тела с заготовкой Stock", "fail",
            f"{label}: 3D-тело ({g_txt} мм) БОЛЬШЕ заготовки Stock ({s_txt} мм) на {max_over:.1f} мм — "
            f"деталь не вырезать из указанной заготовки",
            value=round(max_over, 3), unit="mm", op="<=", threshold=round(tol, 3),
            inputs=inputs, duration_ms=ms,
        )
    if max_under > waste and not (operation or "").strip():
        return _mk(
            f"{label}.заготовка", "Совпадение 3D-тела с заготовкой Stock", "warn",
            f"{label}: 3D-тело ({g_txt} мм) меньше заготовки Stock ({s_txt} мм) на {max_under:.1f} мм, "
            f"а обработка в Stock.operation не указана — уточните размеры или припуск",
            value=round(max_under, 3), unit="mm", op="<=", threshold=round(waste, 3),
            severity="warn", inputs=inputs, duration_ms=ms,
        )
    return _mk(
        f"{label}.заготовка", "Совпадение 3D-тела с заготовкой Stock", "pass",
        f"{label}: 3D-тело ({g_txt} мм) укладывается в заготовку Stock ({s_txt} мм)",
        value=round(max(0.0, max_over), 3), unit="mm", op="<=", threshold=round(tol, 3),
        inputs=inputs, duration_ms=ms,
    )


def _align_z_to_vec(solid: Solid, vec: np.ndarray) -> Solid:
    v = vec / np.linalg.norm(vec)
    vx, vy, vz = float(v[0]), float(v[1]), float(v[2])
    if vz > 1.0 - 1e-9:
        return solid
    if vz < -1.0 + 1e-9:
        return rotate(solid, rx=180.0)
    theta = math.degrees(math.acos(max(-1.0, min(1.0, vz))))
    phi = math.degrees(math.atan2(vy, vx))
    return rotate(rotate(solid, ry=theta), rz=phi)


def tool_access(
    *,
    part: Solid,
    obstacles: list[Solid] | tuple[Solid, ...],
    positions: Iterable[Iterable[float]],
    axis: str | list[float],
    bit_d: float = 8.0,
    bit_len: float = 50.0,
    driver_d: float = 65.0,
    driver_len: float = 160.0,
    max_inter_vol: float = 0.5,
    name: str = "доступ инструмента",
) -> CheckResult:
    """Проверка свободного подхода биты и корпуса шуруповёрта к головкам крепежа.

    Вдоль `-axis` (от головки шурупа наружу) строятся два цилиндра:
      1) бита/патрон `bit_d × bit_len` (по умолчанию Ø8 × 50 мм);
      2) корпус шуруповёрта `driver_d × driver_len` (по умолчанию Ø65 × 160 мм).
    Проверяется отсутствие пересечения со всеми уже установленными деталями `obstacles`
    и самой деталью `part` (со сдвигом 2 мм назад от головки).
    """
    t0 = time.perf_counter()
    bd = _positive(bit_d, "bit_d")
    bl = _positive(bit_len, "bit_len")
    dd = _positive(driver_d, "driver_d")
    dl = _positive(driver_len, "driver_len")
    tol_v = _positive(max_inter_vol, "max_inter_vol")

    pts = [np.asarray(list(p), dtype=float) for p in positions]
    if not pts:
        raise ValueError("positions должен содержать хотя бы одну точку крепления")
    for p in pts:
        if p.shape != (3,) or not np.all(np.isfinite(p)):
            raise ValueError(f"некорректная точка крепления {p!r}")

    # Шуруповёрт подходит с противоположной стороны от оси вкручивания!
    approach = -np.asarray(axis_vector(axis), dtype=float)
    obs_list = list(obstacles or [])
    all_bodies = [part, *obs_list]
    inputs = tuple(b.name for b in all_bodies if b.name)

    worst_bit_vol = 0.0
    worst_bit_who = ""
    worst_bit_idx = -1

    worst_drv_vol = 0.0
    worst_drv_who = ""
    worst_drv_idx = -1
    long_bit_clears = True

    bit_base = _align_z_to_vec(cyl_z(bd, 2.0, 2.0 + bl, n=16), approach)
    drv_base = _align_z_to_vec(cyl_z(dd, 2.0 + bl, 2.0 + bl + dl, n=16), approach)
    long_bit_base = _align_z_to_vec(cyl_z(bd, 2.0, 152.0, n=16), approach)
    long_drv_base = _align_z_to_vec(cyl_z(dd, 152.0, 152.0 + dl, n=16), approach)

    for idx, pt in enumerate(pts, 1):
        px, py, pz = float(pt[0]), float(pt[1]), float(pt[2])
        bit_c = move(bit_base, dx=px, dy=py, dz=pz)
        drv_c = move(drv_base, dx=px, dy=py, dz=pz)
        for body in all_bodies:
            bname = body.name or "препятствие"
            vb = inter_vol(bit_c, body)
            if vb > worst_bit_vol:
                worst_bit_vol = vb
                worst_bit_who = bname
                worst_bit_idx = idx
            vd = inter_vol(drv_c, body)
            if vd > worst_drv_vol:
                worst_drv_vol = vd
                worst_drv_who = bname
                worst_drv_idx = idx

        if worst_drv_vol > tol_v and worst_bit_vol <= tol_v:
            lbit_c = move(long_bit_base, dx=px, dy=py, dz=pz)
            ldrv_c = move(long_drv_base, dx=px, dy=py, dz=pz)
            for body in all_bodies:
                if inter_vol(lbit_c, body) > tol_v or inter_vol(ldrv_c, body) > tol_v:
                    long_bit_clears = False
                    break

    ms = (time.perf_counter() - t0) * 1000
    if worst_bit_vol > tol_v:
        return _mk(
            f"{name}.доступ", "Доступ шуруповёрта к крепежу", "fail",
            f"{name}: к точке #{worst_bit_idx} нет доступа даже битой Ø{bd:g}×{bl:g} мм — "
            f"пересечение {worst_bit_vol:.1f} мм³ с «{worst_bit_who}»; смените порядок сборки `order` или ось крепежа",
            value=round(worst_bit_vol, 2), unit="mm³", op="<=", threshold=round(tol_v, 2),
            inputs=inputs, duration_ms=ms,
        )
    if worst_drv_vol > tol_v:
        tip = (
            "проходит длинная бита 150 мм — укажите её в tools"
            if long_bit_clears else
            "нужна угловая насадка или смена порядка сборки `order`"
        )
        return _mk(
            f"{name}.доступ", "Доступ шуруповёрта к крепежу", "fail",
            f"{name}: корпус шуруповёрта (Ø{dd:g}×{dl:g} мм) в точке #{worst_drv_idx} упирается в "
            f"«{worst_drv_who}» ({worst_drv_vol:.0f} мм³); {tip}",
            value=round(worst_drv_vol, 2), unit="mm³", op="<=", threshold=round(tol_v, 2),
            inputs=inputs, duration_ms=ms,
        )
    return _mk(
        f"{name}.доступ", "Доступ шуруповёрта к крепежу", "pass",
        f"{name}: все {len(pts)} точек свободны для биты Ø{bd:g}×{bl:g} и шуруповёрта Ø{dd:g}×{dl:g} мм",
        value=0.0, unit="mm³", op="<=", threshold=round(tol_v, 2),
        inputs=inputs, duration_ms=ms,
    )


def hole_alignment(
    *,
    part: Solid,
    against: Solid,
    positions: Iterable[Iterable[float]],
    axis: str | list[float],
    clearance_d: float,
    pilot_d: float | None = None,
    name: str = "соосность отверстий",
) -> CheckResult:
    """Проверить, что проходные отверстия в `part` (и направляющие в `against`) просверлены соосно в `positions`."""
    t0 = time.perf_counter()
    cd = _positive(clearance_d, "clearance_d")
    pd = _positive(pilot_d, "pilot_d") if pilot_d is not None else None
    pts = [np.asarray(list(p), dtype=float) for p in positions]
    if not pts:
        raise ValueError("positions должен содержать хотя бы одну точку")
    av = np.asarray(axis_vector(axis), dtype=float)
    inputs = tuple(x for x in (part.name, against.name) if x)

    missing_through: list[int] = []
    missing_pilot: list[int] = []

    # Ортонормированный базис перпендикулярно оси отверстия.
    ref_v = np.array([1.0, 0.0, 0.0]) if abs(av[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
    u_perp = np.cross(av, ref_v)
    u_perp = u_perp / max(float(np.linalg.norm(u_perp)), 1e-12)
    v_perp = np.cross(av, u_perp)
    ring_dirs = (u_perp, -u_perp, v_perp, -v_perp)

    for idx, pt in enumerate(pts, 1):
        # Луч строго по центру отверстия должен проходить сквозь `part` без попадания в материал,
        # но вокруг отверстия на радиусе ~0.75*cd обязан быть материал `part` (защита от точки в воздухе).
        start = pt - av * 2.0
        hit = ray_hit(part, start, av, max_dist=120.0)
        ring_hits = sum(
            1 for d_vec in ring_dirs
            if ray_hit(part, pt + d_vec * (cd * 0.75) - av * 2.0, av, max_dist=120.0) is not None
        )
        if hit is not None or ring_hits == 0:
            missing_through.append(idx)
        if pd is not None:
            # Для направляющего отверстия проверяем свободный заход хотя бы на 1.5 мм внутрь `against`.
            h_ag = ray_hit(against, start, av, max_dist=120.0)
            if h_ag is not None:
                ref_hits = [
                    ray_hit(against, pt + d_vec * max(cd, pd * 1.5) - av * 2.0, av, max_dist=120.0)
                    for d_vec in ring_dirs
                ]
                ref_dists = [h[0] for h in ref_hits if h is not None]
                if not ref_dists or h_ag[0] <= min(ref_dists) + 1.5:
                    missing_pilot.append(idx)

    ms = (time.perf_counter() - t0) * 1000
    if missing_through or missing_pilot:
        parts_msg = []
        if missing_through:
            parts_msg.append(f"в «{part.name or 'детали'}» нет проходного отверстия Ø{cd:g} в точках {missing_through}")
        if missing_pilot:
            parts_msg.append(f"в «{against.name or 'базе'}» нет направляющего отверстия Ø{pd:g} в точках {missing_pilot}")
        return _mk(
            f"{name}.соосность", "Соосность отверстий под крепёж", "fail",
            f"{name}: " + "; ".join(parts_msg),
            value=float(len(missing_through) + len(missing_pilot)), unit="шт",
            op="==", threshold=0.0, inputs=inputs, duration_ms=ms,
        )
    return _mk(
        f"{name}.соосность", "Соосность отверстий под крепёж", "pass",
        f"{name}: все {len(pts)} отверстий соосны (Ø{cd:g} мм"
        + (f", направляющее Ø{pd:g} мм" if pd is not None else "") + ")",
        value=0.0, unit="шт", op="==", threshold=0.0, inputs=inputs, duration_ms=ms,
    )
