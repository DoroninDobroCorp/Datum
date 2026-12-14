"""Проверки прочности каркаса (`frame_strength`) и эффективности подбора сечений (`sizing_efficiency`).

Целевой запас по умолчанию — 1.5× (рабочий коридор [1.35, 1.85] для дерева/фанеры
и [1.25, 1.65] для изотропных металлов). Система ловит оба вида ошибок:
  * недобор прочности или боковое складывание (SF < 1.35 → fail);
  * неоправданное перетяжеление и перерасход материала (SF > 1.85 без
    обоснования шагом сортамента или `sizing_lock` → warn).
"""

from __future__ import annotations

import math
import time
from typing import Any

from datum.checks.result import CheckResult
from datum.doc.materials import resolve_workshop_material
from datum.frame.solve import FrameReport, solve_frame

__all__ = [
    "PLYWOOD_SERIES_MM",
    "TIMBER_SERIES_MM",
    "METAL_ANGLE_SERIES_MM",
    "discrete_step_check",
    "frame_strength",
    "sizing_efficiency",
]

PLYWOOD_SERIES_MM: tuple[float, ...] = (6.0, 8.0, 9.0, 10.0, 12.0, 15.0, 18.0, 21.0, 24.0)
TIMBER_SERIES_MM: tuple[tuple[float, float], ...] = (
    (15.0, 30.0),
    (18.0, 35.0),
    (18.0, 45.0),
    (20.0, 45.0),
    (22.0, 50.0),
    (28.0, 70.0),
    (38.0, 70.0),
    (45.0, 95.0),
)
METAL_ANGLE_SERIES_MM: tuple[tuple[float, float], ...] = (
    (15.0, 1.5),
    (20.0, 2.0),
    (25.0, 2.0),
    (30.0, 3.0),
    (40.0, 4.0),
)


def _mk(id_: str, title: str, status: str, message: str, **kw) -> CheckResult:
    return CheckResult(id=id_, title=title, group="frame", status=status, message=message, **kw)


def discrete_step_check(
    *,
    kind: str,
    thickness_mm: float,
    width_mm: float,
    sf_current: float,
    governing_mode: str,
    min_sf: float = 1.35,
) -> tuple[bool, str]:
    """Проверить, не вызван ли запас > 1.85× дискретным шагом стандартного сортамента.

    Возвращает `(locked_by_step, suggestion_text)`:
      * `locked_by_step=True` — ближайшая меньшая стандартная толщина/сечение уже
        роняет запас ниже `min_sf` или меньше минимального шага сортамента;
      * `locked_by_step=False` — есть меньший стандартный размер с запасом ≥ `min_sf`,
        в `suggestion_text` указана конкретная рекомендация.
    """
    is_defl = "прогиб" in governing_mode or "складывание" in governing_mode
    is_bend = "изгиб" in governing_mode

    def scaled_sf(w_new: float, t_new: float) -> float:
        if is_defl:
            ratio = (w_new * (t_new ** 3)) / max(width_mm * (thickness_mm ** 3), 1e-9)
        elif is_bend:
            ratio = (w_new * (t_new ** 2)) / max(width_mm * (thickness_mm ** 2), 1e-9)
        else:
            ratio = (w_new * t_new) / max(width_mm * thickness_mm, 1e-9)
        return sf_current * ratio

    if kind == "sheet_wood":
        smaller = [t for t in PLYWOOD_SERIES_MM if t < thickness_mm - 0.4]
        if not smaller:
            return True, f"минимальная стандартная толщина листа ({PLYWOOD_SERIES_MM[0]:g} мм)"
        next_t = smaller[-1]
        if scaled_sf(width_mm, next_t) < min_sf:
            return True, f"меньший стандартный лист {next_t:g} мм роняет запас ниже {min_sf:.2f}×"
        # Находим самый тонкий стандартный лист, который ещё держит min_sf.
        best_t = next_t
        for t in reversed(smaller):
            if scaled_sf(width_mm, t) >= min_sf:
                best_t = t
            else:
                break
        return False, f"достаточно листа {best_t:g} мм (вместо {thickness_mm:g} мм)"

    if kind == "metal":
        # Для тонкостенных уголков/профилей ширина = полка (leg), толщина = толщина стенки (wall):
        # I ∝ leg³·t, W ∝ leg²·t, A ∝ leg·t.
        cur_leg = max(width_mm, thickness_mm)
        cur_wall = min(width_mm, thickness_mm)
        if cur_wall > 0.5 * cur_leg:
            # Если передан OBB уголка (leg × leg) без явной толщины стенки, берём оценку стенки ~10 % полки.
            cur_wall = max(1.5, min(cur_leg * 0.1, 6.0))

        def scaled_metal_sf(leg_new: float, wall_new: float) -> float:
            if is_defl:
                ratio = ((leg_new ** 3) * wall_new) / max((cur_leg ** 3) * cur_wall, 1e-9)
            elif is_bend:
                ratio = ((leg_new ** 2) * wall_new) / max((cur_leg ** 2) * cur_wall, 1e-9)
            else:
                ratio = (leg_new * wall_new) / max(cur_leg * cur_wall, 1e-9)
            return sf_current * ratio

        smaller = [
            s for s in METAL_ANGLE_SERIES_MM
            if (s[0] < cur_leg - 0.5 or (abs(s[0] - cur_leg) <= 0.5 and s[1] < cur_wall - 0.25))
            and scaled_metal_sf(s[0], s[1]) < sf_current * 0.99
        ]
        if not smaller:
            return True, f"минимальный стандартный профиль ({METAL_ANGLE_SERIES_MM[0][0]:g}×{METAL_ANGLE_SERIES_MM[0][1]:g} мм)"
        leg_n, t_n = smaller[-1]
        if scaled_metal_sf(leg_n, t_n) < min_sf:
            return True, f"меньший профиль {leg_n:g}×{t_n:g} мм роняет запас ниже {min_sf:.2f}×"
        best = smaller[-1]
        for s in reversed(smaller):
            if scaled_metal_sf(s[0], s[1]) >= min_sf:
                best = s
            else:
                break
        return False, f"достаточно профиля {best[0]:g}×{best[1]:g} мм"

    # Массив дерева: сравниваем площадь поперечного сечения со стандартным рядом брусков,
    # не предлагая более толстый или более жёсткий брус для широкой тонкой доски.
    cur_area = thickness_mm * width_mm
    smaller = [
        s for s in TIMBER_SERIES_MM
        if s[0] * s[1] < cur_area * 0.92
        and s[0] <= thickness_mm + 1e-6
        and scaled_sf(s[1], s[0]) < sf_current * 0.99
    ]
    if not smaller:
        return True, f"минимальный стандартный брусок ({TIMBER_SERIES_MM[0][0]:g}×{TIMBER_SERIES_MM[0][1]:g} мм)"
    t_n, w_n = smaller[-1]
    if scaled_sf(w_n, t_n) < min_sf:
        return True, f"меньший стандартный брусок {t_n:g}×{w_n:g} мм роняет запас ниже {min_sf:.2f}×"
    best = smaller[-1]
    for s in reversed(smaller):
        if scaled_sf(s[1], s[0]) >= min_sf:
            best = s
        else:
            break
    return False, f"достаточно сечения {best[0]:g}×{best[1]:g} мм (вместо {thickness_mm:g}×{width_mm:g} мм)"


def frame_strength(
    *,
    project: Any,
    proxy: Any = None,
    name: str = "каркас",
) -> list[CheckResult]:
    """Пространственный расчёт прочности, прогиба, бокового складывания и устойчивости по loads.yaml."""
    t0 = time.perf_counter()
    report = solve_frame(project, proxy=proxy)
    ms = (time.perf_counter() - t0) * 1000
    results: list[CheckResult] = []
    part_inputs = tuple(sorted(report.part_min_sf))

    for c in report.cases:
        sf_txt = f"{c.sf_min:.2f}×" if math.isfinite(c.sf_min) else "∞"
        msg = (
            f"{name} [{c.case_id} — {c.title}]: запас {sf_txt} (нужно ≥ {c.required_safety:.2f}×), "
            f"прогиб {c.max_deflection_mm:.2f} мм, боковой увод {c.max_sway_mm:.2f} мм; "
            f"лимитирует: {c.governing}"
        )
        if c.equilibrium_rel_err >= 1e-4:
            msg += f" [ОШИБКА равновесия {c.equilibrium_rel_err:.2e}]"
        results.append(_mk(
            f"{name}.{c.case_id}", f"Прочность каркаса: {c.title}",
            "pass" if c.ok else "fail", msg,
            value=round(c.sf_min, 3) if math.isfinite(c.sf_min) else None,
            unit="×", op=">=", threshold=round(c.required_safety, 3),
            inputs=part_inputs, duration_ms=ms / max(len(report.cases), 1),
        ))
    return results


def sizing_efficiency(
    *,
    project: Any,
    proxy: Any = None,
    target_safety: float | None = None,
    safety_band: list[float] | tuple[float, float] | None = None,
    name: str = "оптимальность",
) -> list[CheckResult]:
    """Контроль целевого запаса прочности ~1.5× (коридор [1.35, 1.85]) против перетяжеления.

    Проверяет каждую конструкционную деталь на попадание в целевой коридор:
      * SF < band_lo → fail (не держит нагрузку);
      * SF ∈ [band_lo, band_hi] → pass (оптимальный подбор);
      * SF > band_hi → проверяет `sizing_lock` и `discrete_step_check`; если деталь
        не зажата шагом сортамента и не зафиксирована — выдаёт `warn` (перетяжелено!)
        с конкретной рекомендацией меньшего сечения.
    """
    t0 = time.perf_counter()
    report: FrameReport = solve_frame(project, proxy=proxy)
    t_sf = float(target_safety) if target_safety is not None else report.target_safety
    band = tuple(float(v) for v in safety_band) if safety_band is not None else report.safety_band
    if len(band) != 2 or band[0] < 1.0 or band[1] <= band[0]:
        raise ValueError(f"safety_band должен быть парой [мин, макс] с 1.0 <= мин < макс, получено {band!r}")

    ms = (time.perf_counter() - t0) * 1000
    built = project.build(overrides=proxy.values if proxy is not None else None)
    results: list[CheckResult] = []

    for pname, (sf, mode, case_id) in sorted(report.part_min_sf.items()):
        pdef = project.parts.get(pname)
        mat = resolve_workshop_material(pdef.stock.material) if (pdef and pdef.stock) else None
        kind = mat.kind if mat is not None else "wood"
        mat_name = report.part_material.get(pname, "")
        mass_kg = report.part_mass_g.get(pname, 0.0) / 1000.0

        # Для изотропных металлов допускаем более узкий коридор [1.25, 1.65], если не задан явно.
        if safety_band is None and kind == "metal":
            b_lo, b_hi = (min(band[0], 1.25), min(band[1], 1.65))
        else:
            b_lo, b_hi = band

        # Получаем габариты поперечного сечения для discrete_step_check.
        ext = sorted(
            (built[pname].solid.bbox_extents() if hasattr(built[pname].solid, "bbox_extents")
             else _solid_extents(built[pname].solid)),
            reverse=True,
        )
        width_mm, thick_mm = ext[1], ext[2]
        if kind == "metal" and pdef is not None and pdef.stock is not None and pdef.stock.dimensions:
            vals_p = proxy.values if proxy is not None else project.params.resolve()
            sdims = pdef.stock.sizes(project.params, vals_p)
            wall_d = sdims.get("толщина") or sdims.get("стенка")
            leg_d = sdims.get("полка") or sdims.get("полка_а") or sdims.get("полка_a") or sdims.get("ширина")
            if wall_d is not None and wall_d > 0:
                thick_mm = float(wall_d)
            if leg_d is not None and leg_d > 0:
                width_mm = float(leg_d)

        if sf < b_lo:
            results.append(_mk(
                f"{name}.{pname}", f"Подбор сечения: {pname}", "fail",
                f"{pname} ({mat_name}): фактический запас {sf:.2f}× < {b_lo:.2f}× "
                f"(целевой {t_sf:.2f}×, случай «{case_id}»); лимитирует: {mode}",
                value=round(sf, 3), unit="×", op="in", threshold=(b_lo, b_hi),
                inputs=(pname,), duration_ms=ms / max(len(report.part_min_sf), 1),
            ))
            continue

        if sf <= b_hi:
            util_pct = 100.0 / sf
            results.append(_mk(
                f"{name}.{pname}", f"Подбор сечения: {pname}", "pass",
                f"{pname} ({mat_name}): оптимальный запас {sf:.2f}× (использование {util_pct:.0f} %, "
                f"масса {mass_kg:.2f} кг), лимитирует: {mode}",
                value=round(sf, 3), unit="×", op="in", threshold=(b_lo, b_hi),
                inputs=(pname,), duration_ms=ms / max(len(report.part_min_sf), 1),
            ))
            continue

        # SF > b_hi: проверяем sizing_lock и discrete_step_check.
        lock_reason = report.sizing_lock.get(pname)
        if lock_reason:
            sf_txt = f"{sf:.2f}×" if math.isfinite(sf) else "∞"
            results.append(_mk(
                f"{name}.{pname}", f"Подбор сечения: {pname}", "pass",
                f"{pname} ({mat_name}): запас {sf_txt} зафиксирован (`sizing_lock`: {lock_reason})",
                value=round(sf, 3) if math.isfinite(sf) else None,
                unit="×", op=">=", threshold=b_lo, inputs=(pname,),
            ))
            continue

        if not math.isfinite(sf):
            results.append(_mk(
                f"{name}.{pname}", f"Подбор сечения: {pname}", "pass",
                f"{pname} ({mat_name}): вспомогательная/ненагруженная деталь (нагрузка ≈ 0 Н)",
                inputs=(pname,),
            ))
            continue

        step_locked, tip = discrete_step_check(
            kind=kind, thickness_mm=thick_mm, width_mm=width_mm,
            sf_current=sf, governing_mode=mode, min_sf=b_lo,
        )
        if step_locked:
            results.append(_mk(
                f"{name}.{pname}", f"Подбор сечения: {pname}", "pass",
                f"{pname} ({mat_name}): запас {sf:.2f}× — минимально возможный стандартный шаг сортамента ({tip})",
                value=round(sf, 3), unit="×", op=">=", threshold=b_lo, inputs=(pname,),
            ))
        else:
            util_pct = 100.0 / sf
            results.append(_mk(
                f"{name}.{pname}", f"Подбор сечения: {pname}", "warn",
                f"{pname} ({mat_name}): фактический запас {sf:.1f}× при целевом {t_sf:.2f}× "
                f"(использование всего {util_pct:.1f} %, масса {mass_kg:.2f} кг). "
                f"Изделие перетяжелено: {tip}.",
                value=round(sf, 3), unit="×", op="in", threshold=(b_lo, b_hi),
                severity="warn", inputs=(pname,),
            ))

    return results


def _solid_extents(solid) -> tuple[float, float, float]:
    from datum.geom.measure import extents

    return extents(solid)
