"""Операции Уровня 2: расчёт пространственной рамы (`frame_solve`) и автоподбор сечений (`optimize_sizing`)."""

from __future__ import annotations

import itertools
import math
from dataclasses import replace
from typing import Annotated, Any

from datum.doc.materials import resolve_workshop_material
from datum.frame.solve import solve_frame
from datum.tools.ops_base import Project, _err, _guard, open_project
from datum.tools.registry import Arg, op

__all__ = ["frame_solve", "optimize_sizing"]


@op("frame_solve", cli_name="frame", group="проверки",
    isolate=True,
    title="Пространственный расчёт рамы и плит (Уровень 2)",
    summary=("Запустить быстрый расчёт каркаса/плит на базе PyNiteFEA (P-Delta) с податливыми "
             "узлами крепежа K_ser, ползучестью дерева k_def и проверкой опор на опрокидывание и скольжение."),
    exit_code=lambda r: 1 if (r.get("error") or not r.get("ok", False)) else 0)
async def frame_solve(
    project: Project,
) -> dict[str, Any]:
    def run():
        pr = open_project(project)
        rep = solve_frame(pr)
        d = rep.as_dict()
        lines = [
            f"Расчёт каркаса ({rep.solver_mode}, {rep.duration_ms:.0f} мс), "
            f"полная масса: {rep.total_mass_g / 1000:.2f} кг",
            f"Целевой запас: {rep.target_safety:.2f}× (коридор {rep.safety_band[0]:.2f}–{rep.safety_band[1]:.2f}×)",
        ]
        for c in rep.cases:
            mark = "OK  " if c.ok else "FAIL"
            sf_t = f"{c.sf_min:.2f}×" if math.isfinite(c.sf_min) else "∞"
            lines.append(
                f"  {mark} [{c.case_id}] {c.title}: запас {sf_t} (нужно ≥ {c.required_safety:.2f}×), "
                f"прогиб {c.max_deflection_mm:.2f} мм, увод {c.max_sway_mm:.2f} мм — {c.governing}"
            )
        lines.append("\nПо деталям:")
        for pname, (sf, mode, cid) in sorted(rep.part_min_sf.items()):
            sf_t = f"{sf:.2f}×" if math.isfinite(sf) else "∞"
            lines.append(
                f"  {pname} ({rep.part_material[pname]}, {rep.part_mass_g[pname]:.0f} г): "
                f"запас {sf_t} [{cid}] — {mode}"
            )
        if rep.warnings:
            lines.append("\nПредупреждения:")
            for w in rep.warnings:
                lines.append(f"  ! {w}")
        lines.append(f"\nИТОГ: {'OK' if rep.ok else 'FAIL'} (мин. запас {rep.sf_min:.2f}×)")
        d["report"] = "\n".join(lines)
        return d

    return _guard(run)


def _with_species_override(project, species_name: str):
    """Создать копию проекта с заменой породы деревянных деталей `Stock(kind='wood')` для сравнения пород."""
    mat = resolve_workshop_material(species_name)
    if mat is None:
        raise ValueError(f"неизвестная порода {species_name!r} для сравнения в optimize_sizing")
    new_parts = {}
    for pname, pdef in project.parts.items():
        if pdef.stock is not None and pdef.stock.kind == "wood":
            st = pdef.stock
            # Меняем только массив дерева (не фанеру), если целевая порода — массив,
            # или все деревянные детали, если явно указана фанера/плита.
            orig_mat = resolve_workshop_material(st.material)
            if orig_mat is None or orig_mat.kind == mat.kind:
                new_parts[pname] = replace(pdef, stock=replace(st, material=mat.name))
            else:
                new_parts[pname] = pdef
        else:
            new_parts[pname] = pdef
    from datum.doc.materials import workshop_material_params

    new_params = project.params.with_defaults(workshop_material_params(mat.name))
    return replace(project, parts=new_parts, params=new_params)


@op("optimize_sizing", cli_name="rightsize", group="проверки",
    isolate=True,
    title="Подбор оптимальных сечений под целевой запас 1.5×",
    summary=("Перебирает стандартные ряды сечений/толщин (и опционально породы древесины, например "
             "«Сосна обыкновенная» против «Орегонская сосна») и находит самый лёгкий вариант с запасом "
             "≥ целевого 1.5× (без перетяжеления и без молчаливой правки params/base.yaml)."))
async def optimize_sizing(
    project: Project,
    grid: Annotated[dict[str, list[float]] | None,
                    Arg(help="словарь «имя_параметра: [значения, …]» для перебора, например "
                             "{'DECK_T': [8, 10, 12, 15, 18]}")] = None,
    species: Annotated[list[str] | None,
                       Arg(help="опциональный список пород для сравнения, например "
                                "['Сосна обыкновенная', 'Орегонская сосна']")] = None,
    target_safety: Annotated[float, Arg(help="целевой минимальный запас прочности (по умолчанию 1.5)")] = 1.5,
    max_candidates: Annotated[int, Arg(help="максимум комбинаций на породу (защита от взрыва сетки)")] = 64,
) -> dict[str, Any]:
    def run():
        if not math.isfinite(target_safety) or target_safety < 1.0:
            return _err(f"target_safety должен быть >= 1.0, получено {target_safety!r}")
        if not isinstance(max_candidates, int) or max_candidates < 1 or max_candidates > 500:
            return _err(f"max_candidates должен быть целым от 1 до 500, получено {max_candidates!r}")

        pr = open_project(project)
        if pr.loads is None or not pr.loads.cases:
            return _err("для optimize_sizing нужен файл loads.yaml с расчётными случаями")

        param_grid: dict[str, list[float]] = {}
        if grid:
            for k, vals in grid.items():
                if k not in pr.params:
                    return _err(f"параметра {k!r} нет в params/base.yaml")
                if not isinstance(vals, list) or not vals:
                    return _err(f"grid[{k!r}] должен быть непустым списком положительных чисел")
                clean_vals = []
                for v in vals:
                    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
                        return _err(f"grid[{k!r}] содержит недопустимое значение {v!r}")
                    clean_vals.append(float(v))
                param_grid[k] = sorted(set(clean_vals))
        else:
            # Автоматически подбираем варьируемые параметры толщин/ширин из Stock.dimensions!
            for pdef in pr.parts.values():
                if pdef.stock is None:
                    continue
                t_ref = pdef.stock.dimensions.get("толщина")
                if isinstance(t_ref, str) and t_ref in pr.params and t_ref not in param_grid:
                    mat = resolve_workshop_material(pdef.stock.material)
                    if mat is not None and mat.kind == "sheet_wood":
                        param_grid[t_ref] = [6.0, 8.0, 10.0, 12.0, 15.0, 18.0]
                    elif mat is not None and mat.kind == "wood":
                        param_grid[t_ref] = [18.0, 22.0, 28.0, 38.0, 45.0]
            if not param_grid:
                return _err("не удалось автоматически определить параметры сечений — передайте аргумент grid")

        keys = list(param_grid.keys())
        combos = list(itertools.product(*(param_grid[k] for k in keys)))
        if len(combos) > max_candidates:
            # Равномерная выборка, сохраняя края.
            step = max(1, len(combos) // max_candidates)
            combos = combos[::step][:max_candidates]

        species_list = list(species) if species else [None]
        by_species: list[dict[str, Any]] = []
        all_candidates: list[dict[str, Any]] = []

        for sp in species_list:
            pr_sp = _with_species_override(pr, sp) if sp is not None else pr
            sp_label = sp or "текущие материалы проекта"
            evaluated: list[dict[str, Any]] = []
            for combo_vals in combos:
                ov = dict(zip(keys, combo_vals))
                try:
                    rep = solve_frame(pr_sp, overrides=ov)
                except Exception:
                    continue
                max_defl = max((c.max_deflection_mm for c in rep.cases), default=0.0)
                evaluated.append({
                    "species": sp_label,
                    "overrides": ov,
                    "sf_min": round(rep.sf_min, 3) if math.isfinite(rep.sf_min) else None,
                    "mass_g": round(rep.total_mass_g, 1),
                    "max_deflection_mm": round(max_defl, 3),
                    "governing": rep.governing,
                    "feasible": rep.ok and (rep.sf_min >= target_safety),
                })

            feasible = [e for e in evaluated if e["feasible"]]
            # Самый лёгкий допустимый вариант с SF >= target_safety (при равенстве — ближайший к target_safety сверху!).
            best = (
                min(feasible, key=lambda e: (e["mass_g"], abs((e["sf_min"] or 999.0) - target_safety)))
                if feasible else None
            )
            by_species.append({
                "species": sp_label,
                "best": best,
                "n_tested": len(evaluated),
                "n_feasible": len(feasible),
                "candidates": sorted(evaluated, key=lambda e: (not e["feasible"], e["mass_g"])),
            })
            all_candidates.extend(evaluated)

        feasible_all = [b["best"] for b in by_species if b["best"] is not None]
        overall_best = min(feasible_all, key=lambda e: e["mass_g"]) if feasible_all else None

        lines = [
            f"Подбор оптимальных сечений под целевой запас ≥ {target_safety:.2f}× "
            f"(варьируются: {', '.join(keys)}):",
        ]
        for row in by_species:
            b = row["best"]
            if b is None:
                lines.append(f"  [{row['species']}]: подходящего варианта с SF ≥ {target_safety:.2f}× не найдено")
            else:
                ov_txt = ", ".join(f"{k}={v:g}" for k, v in b["overrides"].items())
                lines.append(
                    f"  [{row['species']}]: ЛУЧШИЙ {ov_txt} → масса {b['mass_g'] / 1000:.2f} кг, "
                    f"запас {b['sf_min']:.2f}×, прогиб {b['max_deflection_mm']:.2f} мм ({b['governing']})"
                )
        lines.append("\nПараметры в params/base.yaml НЕ изменялись — примените выбранный вариант через param_set.")
        return {
            "ok": overall_best is not None,
            "target_safety": target_safety,
            "best": overall_best,
            "by_species": by_species,
            "report": "\n".join(lines),
        }

    return _guard(run)
