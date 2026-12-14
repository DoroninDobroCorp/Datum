"""Решатель пространственной рамы/плит (Уровень 2, P-Delta на PyNiteFEA) и эталонная самопроверка."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from datum.checks.joints import compute_fastener_capacity, find_contact_patch, resolve_grain_vector
from datum.doc.connections import FASTENER_KINDS, axis_vector
from datum.doc.loads import Loads
from datum.doc.materials import ADHESIVE_CATALOG, k_mod_for_duration
from datum.frame.builder import FrameBuild, JointLink, PartElement, build_frame_model

__all__ = [
    "PartStressResult",
    "JointStressResult",
    "SupportCheckResult",
    "CaseResult",
    "FrameReport",
    "solve_frame",
    "verify_frame",
]


@dataclass(frozen=True)
class PartStressResult:
    """Прочностной и деформационный итог по одной детали в одном случае нагружения."""

    part: str
    case_id: str
    material_code: str
    material_name: str
    mass_g: float
    sigma_mpa: float
    sigma_allow_mpa: float
    tau_mpa: float
    tau_allow_mpa: float
    w_inst_mm: float
    w_fin_mm: float
    w_allow_mm: float
    sway_mm: float
    sway_allow_mm: float
    sf_strength: float
    sf_deflection: float
    sf_sway: float
    sf_min: float
    governing_mode: str


@dataclass(frozen=True)
class JointStressResult:
    """Итог по узлу соединений (шурупы/болты/шканты/клей) в одном случае нагружения."""

    link_id: str
    case_id: str
    force_n: float
    moment_nmm: float
    k_v_n_mm: float
    k_theta_nmm_rad: float
    sf_joint: float
    governing_mode: str
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class SupportCheckResult:
    """Проверка равновесия, отрыва (опрокидывания) и скольжения опоры."""

    part: str
    node: str
    case_id: str
    condition: str
    rx_n: float
    ry_n: float
    rz_n: float
    uplift: bool
    sliding: bool
    friction_mu: float | None
    slip_ratio: float | None


@dataclass(frozen=True)
class CaseResult:
    """Сводка по одному расчётному случаю нагружения."""

    case_id: str
    title: str
    kind: str
    required_safety: float
    equilibrium_rel_err: float
    max_deflection_mm: float
    max_sway_mm: float
    sf_min: float
    governing: str
    ok: bool
    parts: tuple[PartStressResult, ...]
    joints: tuple[JointStressResult, ...]
    supports: tuple[SupportCheckResult, ...]


@dataclass
class FrameReport:
    """Полный отчёт расчёта Уровня 2 по всем случаям `loads.yaml`."""

    ok: bool
    cases: tuple[CaseResult, ...]
    part_min_sf: dict[str, tuple[float, str, str]]          # part -> (sf_min, mode, case_id)
    part_mass_g: dict[str, float]
    part_material: dict[str, str]                           # part -> material name
    total_mass_g: float
    sf_min: float
    governing: str
    target_safety: float
    safety_band: tuple[float, float]
    sizing_lock: dict[str, str]
    warnings: list[str] = field(default_factory=list)
    duration_ms: float = 0.0
    solver_mode: str = "P-Delta"

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "solver_mode": self.solver_mode,
            "sf_min": round(self.sf_min, 3) if math.isfinite(self.sf_min) else None,
            "governing": self.governing,
            "target_safety": self.target_safety,
            "safety_band": list(self.safety_band),
            "total_mass_g": round(self.total_mass_g, 1),
            "duration_ms": round(self.duration_ms, 1),
            "warnings": list(self.warnings),
            "part_min_sf": {
                k: {
                    "sf": round(v[0], 3) if math.isfinite(v[0]) else None,
                    "mode": v[1],
                    "case": v[2],
                    "mass_g": round(self.part_mass_g.get(k, 0.0), 1),
                    "material": self.part_material.get(k, ""),
                }
                for k, v in self.part_min_sf.items()
            },
            "cases": [
                {
                    "id": c.case_id,
                    "title": c.title,
                    "kind": c.kind,
                    "ok": c.ok,
                    "required_safety": c.required_safety,
                    "sf_min": round(c.sf_min, 3) if math.isfinite(c.sf_min) else None,
                    "governing": c.governing,
                    "max_deflection_mm": round(c.max_deflection_mm, 3),
                    "max_sway_mm": round(c.max_sway_mm, 3),
                    "equilibrium_rel_err": round(c.equilibrium_rel_err, 8),
                }
                for c in self.cases
            ],
        }


def _safe_div(num: float, den: float) -> float:
    if den <= 1e-12:
        return float("inf")
    return num / den


def _evaluate_link_capacity(
    link: JointLink,
    fb: FrameBuild,
    built: dict,
    combo: str,
    service_duration: str,
) -> JointStressResult:
    """Передать узловые реакции элемента-связки в проверки крепежа и клея Уровня 1."""
    mem = fb.model.members[link.member_name]
    # Снимаем максимальные усилия на концах элемента-связки.
    N_abs = max(abs(float(mem.axial(0.0, combo))), abs(float(mem.axial(mem.L(), combo))))
    Vy_abs = max(abs(float(mem.shear("Fy", 0.0, combo))), abs(float(mem.shear("Fy", mem.L(), combo))))
    Vz_abs = max(abs(float(mem.shear("Fz", 0.0, combo))), abs(float(mem.shear("Fz", mem.L(), combo))))
    My_abs = max(abs(float(mem.moment("My", 0.0, combo))), abs(float(mem.moment("My", mem.L(), combo))))
    Mz_abs = max(abs(float(mem.moment("Mz", 0.0, combo))), abs(float(mem.moment("Mz", mem.L(), combo))))
    T_abs = max(abs(float(mem.torque(0.0, combo))), abs(float(mem.torque(mem.L(), combo))))

    F_tot = math.sqrt(N_abs * N_abs + Vy_abs * Vy_abs + Vz_abs * Vz_abs)
    V_tot = math.hypot(Vy_abs, Vz_abs)
    M_tot = math.sqrt(My_abs * My_abs + Mz_abs * Mz_abs + T_abs * T_abs)

    if not link.connections:
        return JointStressResult(
            link_id=link.id, case_id=combo, force_n=F_tot, moment_nmm=M_tot,
            k_v_n_mm=link.k_v_n_mm, k_theta_nmm_rad=link.k_theta_nmm_rad,
            sf_joint=float("inf"), governing_mode="связь_без_connections",
            notes=("соединение не объявлено в assembly.yaml",),
        )

    mat_a = fb.parts[link.part_a].material
    mat_b = fb.parts[link.part_b].material
    solid_a = built[link.part_a].solid
    solid_b = built[link.part_b].solid

    # Суммируем несущую способность всех метизов и клея в этом стыке.
    total_Fv_rd = 0.0
    total_Fax_rd = 0.0
    total_M_rd = 0.0
    notes: list[str] = []

    for c in link.connections:
        if c.kind in FASTENER_KINDS and c.fastener is not None:
            m1 = fb.parts[c.part].material if c.part in fb.parts else mat_a
            m2 = fb.parts[c.against].material if c.against in fb.parts else mat_b
            s_ag = built[c.against].solid if c.against in built else solid_b
            p_pe = fb.parts[c.part] if c.part in fb.parts else fb.parts[link.part_a]
            t1_est = max(2.0, min(p_pe.thickness_mm, float(c.fastener.length_mm) * 0.6))
            t_pen = max(2.0, float(c.fastener.length_mm) - t1_est)
            l_ef = min(float(c.fastener.thread_length_mm or t_pen), t_pen)
            hd = float(c.fastener.head_d_mm or (2.0 * float(c.fastener.d_outer_mm)))
            av = np.asarray(axis_vector(c.axis), dtype=float) if c.axis is not None else None
            p_ag = fb.parts[c.against] if c.against in fb.parts else fb.parts[link.part_b]
            g2 = resolve_grain_vector(s_ag, p_ag.grain_dir)
            cap = compute_fastener_capacity(
                mat_part=m1, mat_against=m2,
                d_outer_mm=float(c.fastener.d_outer_mm),
                d_root_mm=float(c.fastener.d_root_mm) if c.fastener.d_root_mm is not None else None,
                t1_mm=t1_est, t_pen_mm=t_pen, l_ef_mm=l_ef, head_d_mm=hd,
                kind=c.kind, predrilled=(c.fastener.pilot_d_mm is not None),
                yield_moment_nmm=float(c.fastener.yield_moment_nmm) if c.fastener.yield_moment_nmm is not None else None,
                steel_f_uk_mpa=float(c.fastener.steel_f_uk_mpa) if c.fastener.steel_f_uk_mpa is not None else None,
                axis_vec=av, grain_against_vec=g2, service_duration=service_duration,
            )
            pts = [np.asarray(p, dtype=float) for p in c.positions]
            n_f = len(pts)
            total_Fv_rd += n_f * cap.F_v_rd
            total_Fax_rd += n_f * cap.F_ax_rd
            if n_f >= 2:
                ctr = np.mean(pts, axis=0)
                arm_sum = sum(float(np.linalg.norm(p - ctr)) for p in pts)
                total_M_rd += arm_sum * min(cap.F_ax_rd, cap.F_v_rd)
            else:
                # Одиночный шуруп держит момент только малым плечом головки/опирания.
                total_M_rd += max(hd, 8.0) * 0.5 * cap.F_ax_rd
            if cap.is_end_grain:
                notes.append(f"{c.id}: вкручивание в торец (вырыв ослаблен)")
        elif c.kind == "glue" and c.glue is not None:
            patch = find_contact_patch(solid_a, solid_b)
            if patch is not None:
                adh = ADHESIVE_CATALOG.get(c.glue.adhesive.upper())
                if c.glue.shear_strength_mpa is None and adh is None:
                    raise ValueError(f"неизвестный клей {c.glue.adhesive!r} в соединении {c.id!r}; задайте shear_strength_mpa явно")
                if c.glue.peel_strength_mpa is None and adh is None:
                    raise ValueError(f"неизвестный клей {c.glue.adhesive!r} в соединении {c.id!r}; задайте peel_strength_mpa явно")
                kmod = min(k_mod_for_duration(mat_a, service_duration),
                           k_mod_for_duration(mat_b, service_duration))
                # Учитываем 4× штраф при склейке в торец древесины (угол волокон к нормали < 25°), как в glue_joint!
                n_vec = np.asarray(patch.normal, dtype=float)
                g_a = resolve_grain_vector(solid_a, fb.parts[link.part_a].grain_dir)
                g_b = resolve_grain_vector(solid_b, fb.parts[link.part_b].grain_dir)
                end_grain = False
                if g_a is not None and mat_a.kind == "wood":
                    if math.degrees(math.acos(min(1.0, abs(float(np.dot(g_a, n_vec)))))) < 25.0:
                        end_grain = True
                if g_b is not None and mat_b.kind == "wood":
                    if math.degrees(math.acos(min(1.0, abs(float(np.dot(g_b, n_vec)))))) < 25.0:
                        end_grain = True
                eg_factor = 0.25 if end_grain else 1.0
                if end_grain:
                    notes.append(f"{c.id}: склейка в торец древесины (прочность снижена в 4×)")

                tau_adh = float(c.glue.shear_strength_mpa) if c.glue.shear_strength_mpa is not None else adh.shear_strength_mpa  # type: ignore[union-attr]
                peel_adh = float(c.glue.peel_strength_mpa) if c.glue.peel_strength_mpa is not None else adh.peel_strength_mpa  # type: ignore[union-attr]
                tau_allow = min(tau_adh, kmod * mat_a.f_v, kmod * mat_b.f_v) * eg_factor
                peel_allow = min(peel_adh, kmod * mat_a.f_t90, kmod * mat_b.f_t90) * eg_factor
                total_Fv_rd += tau_allow * patch.area_mm2
                total_Fax_rd += peel_allow * patch.area_mm2
                # I_u = Iuu = ∫(u-cu)² dA (плечо u_extent/2), I_v = Ivv = ∫(v-cv)² dA (плечо v_extent/2).
                w_patch = min(patch.I_u / max(patch.u_extent * 0.5, 1.0),
                              patch.I_v / max(patch.v_extent * 0.5, 1.0))
                total_M_rd += peel_allow * w_patch
        elif c.kind in ("weld", "bracket"):
            total_Fv_rd += 5000.0
            total_Fax_rd += 5000.0
            total_M_rd += 250_000.0

    util_v = V_tot / max(total_Fv_rd, 1e-6) if V_tot > 1e-9 else 0.0
    util_n = N_abs / max(total_Fax_rd, 1e-6) if N_abs > 1e-9 else 0.0
    util_m = M_tot / max(total_M_rd, 1e-6) if M_tot > 1e-9 else 0.0
    util = math.sqrt(util_v ** 2 + (util_n + util_m) ** 2)
    sf_j = _safe_div(1.0, util)

    if util_m >= max(util_v, util_n) and util_m > 1e-9:
        gov = "изгиб_узла"
    elif util_v >= util_n and util_v > 1e-9:
        gov = "срез_крепежа"
    elif util_n > 1e-9:
        gov = "вырыв_крепежа"
    else:
        gov = "крепеж_не_нагружен"

    return JointStressResult(
        link_id=link.id, case_id=combo, force_n=F_tot, moment_nmm=M_tot,
        k_v_n_mm=link.k_v_n_mm, k_theta_nmm_rad=link.k_theta_nmm_rad,
        sf_joint=sf_j, governing_mode=gov, notes=tuple(notes),
    )


def solve_frame(
    project,
    *,
    overrides: dict[str, float] | None = None,
    built: dict | None = None,
    loads: Loads | None = None,
    proxy=None,
) -> FrameReport:
    """Выполнить пространственный расчёт каркаса/плит (P-Delta + реакции + прочность + узлы)."""
    t0 = time.perf_counter()
    eff_overrides = overrides if overrides is not None else (proxy.values if proxy is not None else None)
    if built is None:
        built = project.build(overrides=eff_overrides)
    fb = build_frame_model(project, built=built, loads=loads, overrides=eff_overrides, proxy=proxy)
    model = fb.model

    solver_mode = "P-Delta"
    try:
        model.analyze_PDelta(log=False, check_stability=False, max_iter=30, sparse=True)
    except Exception as exc:
        solver_mode = f"linear (фолбэк после P-Delta: {type(exc).__name__})"
        try:
            model.analyze_linear(log=False, check_stability=False, sparse=True)
        except Exception as exc2:
            # Сингулярная матрица = механизм складывания / незакреплённая конструкция!
            raise ValueError(
                f"конструкция геометрически изменяема (складывается в механизм): {exc2}. "
                f"Проверьте опоры в loads.yaml и связи connections в assembly.yaml"
            ) from exc2

    # Полная высота конструкции H (для оценки допустимого бокового увода H/150).
    all_z = [z for pe in fb.parts.values() for z in (pe.bbox_lo[2], pe.bbox_hi[2])]
    H_total = max(max(all_z) - min(all_z), 50.0)
    sway_allow = H_total / 150.0

    case_results: list[CaseResult] = []
    part_min_sf: dict[str, tuple[float, str, str]] = {}
    all_warnings = list(fb.warnings)

    for case in fb.loads.cases:
        combo = case.id
        duration = case.service_duration or (
            "short_term" if case.kind in ("accidental", "assembly") else fb.loads.service_duration
        )
        include_creep = duration in ("long_term", "medium_term")

        # 1. Равновесие и проверка опор (отрыв / скольжение).
        rx_sum = ry_sum = rz_sum = 0.0
        fric_rx = fric_ry = fric_rz = 0.0
        fric_mus: list[float] = []
        sup_results: list[SupportCheckResult] = []
        any_uplift = False

        for pname, snodes in fb.support_nodes.items():
            for nid, cond, mu in snodes:
                nd = model.nodes[nid]
                rx = float(nd.RxnFX.get(combo, 0.0))
                ry = float(nd.RxnFY.get(combo, 0.0))
                rz = float(nd.RxnFZ.get(combo, 0.0))
                rx_sum += rx
                ry_sum += ry
                rz_sum += rz

                uplift = (cond == "resting_friction") and (rz < -0.5)
                if uplift:
                    any_uplift = True
                if cond == "resting_friction":
                    fric_rx += rx
                    fric_ry += ry
                    fric_rz += max(rz, 0.0)
                    if mu is not None:
                        fric_mus.append(mu)
                slip_ratio = None
                if cond == "resting_friction" and mu is not None and not uplift:
                    horiz = math.hypot(rx, ry)
                    cap_fric = max(mu * max(rz, 0.0), 1e-6)
                    slip_ratio = horiz / cap_fric if horiz > 1e-6 else 0.0
                sup_results.append(SupportCheckResult(
                    part=pname, node=nid, case_id=combo, condition=cond,
                    rx_n=rx, ry_n=ry, rz_n=rz,
                    uplift=uplift, sliding=False, friction_mu=mu, slip_ratio=slip_ratio,
                ))

        # Суммарное скольжение конструкции по опорной поверхности:
        # при жёсткой связи ног через верхнюю плиту нагрузка перераспределяется между опорами,
        # поэтому проскальзывание наступает при |ΣR_xy| > μ_min · ΣR_z.
        any_sliding = False
        if fric_mus:
            mu_eff = min(fric_mus)
            total_horiz = math.hypot(fric_rx, fric_ry)
            if total_horiz > mu_eff * fric_rz + 0.5:
                any_sliding = True
                sup_results = [
                    SupportCheckResult(
                        part=s.part, node=s.node, case_id=s.case_id, condition=s.condition,
                        rx_n=s.rx_n, ry_n=s.ry_n, rz_n=s.rz_n, uplift=s.uplift,
                        sliding=(s.condition == "resting_friction"),
                        friction_mu=s.friction_mu,
                        slip_ratio=total_horiz / max(mu_eff * fric_rz, 1e-6),
                    )
                    for s in sup_results
                ]

        f_app = fb.applied_forces[combo]
        res_vec = f_app + np.array([rx_sum, ry_sum, rz_sum], dtype=float)
        eq_err = float(np.linalg.norm(res_vec) / max(float(np.linalg.norm(f_app)), 1.0))

        # 2. Прочность, прогиб и боковой увод по каждой детали.
        part_res_list: list[PartStressResult] = []
        case_max_w = 0.0
        case_max_sway = 0.0

        for pname, pe in fb.parts.items():
            mat = pe.material
            kmod = k_mod_for_duration(mat, duration)
            sigma_allow = kmod * mat.f_m
            tau_allow = kmod * (mat.f_vr if (mat.f_vr is not None and pe.role == "plate") else mat.f_v)

            # Извлекаем пиковые усилия и перемещения по всем сегментам детали.
            max_My = max_Mz = max_N = max_V = 0.0
            for mname in pe.member_names:
                m = model.members[mname]
                L_m = m.L()
                for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
                    x = L_m * frac
                    max_My = max(max_My, abs(float(m.moment("My", x, combo))))
                    max_Mz = max(max_Mz, abs(float(m.moment("Mz", x, combo))))
                    max_N = max(max_N, abs(float(m.axial(x, combo))))
                    max_V = max(max_V, math.hypot(float(m.shear("Fy", x, combo)),
                                                  float(m.shear("Fz", x, combo))))

            sigma_b = max_My / max(pe.section.W_y, 1e-6) + max_Mz / max(pe.section.W_z, 1e-6)
            sigma_ax = max_N / max(pe.section.area_mm2, 1e-6)
            sigma_tot = sigma_b + sigma_ax
            tau_tot = 1.5 * max_V / max(pe.section.area_mm2, 1e-6)

            # Прогиб и боковой увод узлов детали.
            # Для горизонтальной полки/балки прогиб = разность DZ относительно её концов (или опорных узлов).
            dz_vals = [float(model.nodes[n].DZ.get(combo, 0.0)) for n in pe.node_names]
            dx_vals = [float(model.nodes[n].DX.get(combo, 0.0)) for n in pe.node_names]
            dy_vals = [float(model.nodes[n].DY.get(combo, 0.0)) for n in pe.node_names]

            if pe.long_axis in (0, 1):
                end_dz = 0.5 * (dz_vals[0] + dz_vals[-1])
                w_inst = max(abs(z - end_dz) for z in dz_vals)
                # Если все узлы просели равномерно относительно опор, учитываем и общее перемещение.
                if w_inst < 1e-6:
                    w_inst = max(abs(z) for z in dz_vals)
            else:
                # Вертикальная стойка: поперечный прогиб в X/Y.
                w_inst = max(math.hypot(x - dx_vals[0], y - dy_vals[0]) for x, y in zip(dx_vals, dy_vals))

            creep_mult = (1.0 + mat.k_def) if include_creep else 1.0
            w_fin = w_inst * creep_mult
            w_allow = pe.span_mm / fb.loads.max_deflection_ratio

            # Боковой увод верха детали (racking).
            sway_part = max(math.hypot(x, y) for x, y in zip(dx_vals, dy_vals))
            case_max_w = max(case_max_w, w_fin)
            case_max_sway = max(case_max_sway, sway_part)

            sf_sig = _safe_div(sigma_allow, sigma_tot)
            sf_tau = _safe_div(tau_allow, tau_tot)
            sf_str = min(sf_sig, sf_tau)
            sf_defl = _safe_div(w_allow, w_fin)
            sf_sway = _safe_div(sway_allow, sway_part)

            candidates = [
                (sf_sig, f"изгиб/сжатие ({mat.name})"),
                (sf_tau, f"сдвиг ({mat.name})"),
                (sf_defl, f"прогиб ({mat.name}: {w_fin:.2f}/{w_allow:.2f} мм)"),
                (sf_sway, f"боковое складывание ({sway_part:.2f}/{sway_allow:.2f} мм)"),
            ]
            sf_p, gov_p = min(candidates, key=lambda kv: kv[0])

            pr_item = PartStressResult(
                part=pname, case_id=combo,
                material_code=mat.code, material_name=mat.name,
                mass_g=pe.mass_g,
                sigma_mpa=sigma_tot, sigma_allow_mpa=sigma_allow,
                tau_mpa=tau_tot, tau_allow_mpa=tau_allow,
                w_inst_mm=w_inst, w_fin_mm=w_fin, w_allow_mm=w_allow,
                sway_mm=sway_part, sway_allow_mm=sway_allow,
                sf_strength=sf_str, sf_deflection=sf_defl, sf_sway=sf_sway,
                sf_min=sf_p, governing_mode=gov_p,
            )
            part_res_list.append(pr_item)
            prev = part_min_sf.get(pname)
            if prev is None or sf_p < prev[0]:
                part_min_sf[pname] = (sf_p, gov_p, combo)

        # 3. Узлы соединений.
        joint_res_list = [
            _evaluate_link_capacity(link, fb, built, combo, duration)
            for link in fb.links
        ]
        for jr in joint_res_list:
            for n_txt in jr.notes:
                if n_txt not in all_warnings:
                    all_warnings.append(n_txt)

        # Минимальный запас случая.
        case_candidates: list[tuple[float, str]] = [
            (p.sf_min, f"{p.part}: {p.governing_mode}") for p in part_res_list
        ] + [
            (j.sf_joint, f"узел {j.link_id}: {j.governing_mode}") for j in joint_res_list
        ]
        if any_uplift:
            case_candidates.append((0.0, "опрокидывание: отрыв опоры от поверхности (Rz < 0)"))
        if any_sliding:
            case_candidates.append((0.5, "скольжение по опоре (горизонтальная сила > μ·Rz)"))

        sf_case, gov_case = min(case_candidates, key=lambda kv: kv[0]) if case_candidates else (float("inf"), "нет нагрузки")
        case_ok = (sf_case >= case.required_safety) and (not any_uplift) and (not any_sliding) and (eq_err < 1e-4)

        case_results.append(CaseResult(
            case_id=combo, title=case.title, kind=case.kind,
            required_safety=case.required_safety,
            equilibrium_rel_err=eq_err,
            max_deflection_mm=case_max_w,
            max_sway_mm=case_max_sway,
            sf_min=sf_case, governing=gov_case, ok=case_ok,
            parts=tuple(part_res_list),
            joints=tuple(joint_res_list),
            supports=tuple(sup_results),
        ))

    if case_results:
        worst_case = min(case_results, key=lambda c: c.sf_min)
        global_sf = worst_case.sf_min
        global_gov = f"[{worst_case.case_id}] {worst_case.governing}"
    else:
        global_sf = float("inf")
        global_gov = "нет расчётных случаев"

    part_mass = {n: pe.mass_g for n, pe in fb.parts.items()}
    part_mat = {n: pe.material.name for n, pe in fb.parts.items()}
    return FrameReport(
        ok=all(c.ok for c in case_results) and bool(case_results),
        cases=tuple(case_results),
        part_min_sf=part_min_sf,
        part_mass_g=part_mass,
        part_material=part_mat,
        total_mass_g=sum(part_mass.values()),
        sf_min=global_sf,
        governing=global_gov,
        target_safety=fb.loads.target_safety_factor,
        safety_band=fb.loads.safety_factor_band,
        sizing_lock=dict(fb.loads.sizing_lock),
        warnings=all_warnings,
        duration_ms=(time.perf_counter() - t0) * 1000,
        solver_mode=solver_mode,
    )


def verify_frame() -> dict[str, Any]:
    """Эталонная самопроверка решателя Уровня 2 против точных формул сопромата (< 1 % ошибки).

    Проверяет три аналитических эталона:
      1. Консольная балка под сосредоточенной силой: w = P·L³/(3·E·I), M = P·L;
      2. Шарнирно-опёртая балка под равномерной нагрузкой: w = 5·q·L⁴/(384·E·I), M = q·L²/8;
      3. П-образная рама под боковой силой с шарнирными опорами и угловыми пружинами k_θ
         (податливые vs жёсткие узлы): Δ = F·H³/(6·E·I_c) + F·H²·L/(12·E·I_b) + F·H²/(2·k_θ).
    """
    from Pynite import FEModel3D

    checks: dict[str, dict[str, float | bool]] = {}

    # 1. Консоль: L=500 мм, b=40, h=20, E=10000 МПа, P=100 Н.
    L, b, h, E, P = 500.0, 40.0, 20.0, 10_000.0, 100.0
    Iy = b * (h ** 3) / 12.0
    Iz = h * (b ** 3) / 12.0
    m1 = FEModel3D()
    m1.add_node("N0", 0, 0, 0)
    m1.add_node("N1", L, 0, 0)
    m1.add_material("W", E=E, G=E / 2.6, nu=0.3, rho=0.0)
    m1.add_section("S", A=b * h, Iy=Iy, Iz=Iz, J=b * h ** 3 / 4.0)
    m1.add_member("M1", "N0", "N1", "W", "S")
    m1.def_support("N0", True, True, True, True, True, True)
    m1.add_node_load("N1", "FZ", -P, case="C")
    m1.add_load_combo("C", {"C": 1.0})
    m1.analyze_linear()
    w1_num = abs(m1.nodes["N1"].DZ["C"])
    w1_ref = P * (L ** 3) / (3.0 * E * Iy)
    err1 = abs(w1_num - w1_ref) / w1_ref
    checks["cantilever"] = {"num": w1_num, "ref": w1_ref, "rel_err": err1, "ok": err1 < 0.01}

    # 2. Шарнирно-опёртая балка с равномерной нагрузкой q = 0.5 Н/мм на пролёте L=800 мм.
    L2, q = 800.0, 0.5
    m2 = FEModel3D()
    m2.add_node("A", 0, 0, 0)
    m2.add_node("M", L2 / 2.0, 0, 0)
    m2.add_node("B", L2, 0, 0)
    m2.add_material("W", E=E, G=E / 2.6, nu=0.3, rho=0.0)
    m2.add_section("S", A=b * h, Iy=Iy, Iz=Iz, J=b * h ** 3 / 4.0)
    m2.add_member("M1", "A", "M", "W", "S")
    m2.add_member("M2", "M", "B", "W", "S")
    m2.def_support("A", True, True, True, True, False, True)
    m2.def_support("B", False, True, True, True, False, True)
    m2.add_member_dist_load("M1", "FZ", -q, -q, case="C")
    m2.add_member_dist_load("M2", "FZ", -q, -q, case="C")
    m2.add_load_combo("C", {"C": 1.0})
    m2.analyze_linear()
    w2_num = abs(m2.nodes["M"].DZ["C"])
    w2_ref = 5.0 * q * (L2 ** 4) / (384.0 * E * Iy)
    err2 = abs(w2_num - w2_ref) / w2_ref
    checks["simply_supported_udl"] = {"num": w2_num, "ref": w2_ref, "rel_err": err2, "ok": err2 < 0.01}

    # 3. П-образная рама под боковой силой Fx=100 Н: сравнение жёстких vs податливых углов (k_theta).
    H, W_span, Fx = 400.0, 600.0, 100.0
    Ic = 40.0 * (40.0 ** 3) / 12.0
    Ib = 40.0 * (40.0 ** 3) / 12.0

    def _portal_sway(k_theta: float) -> float:
        mp = FEModel3D()
        # Стойки идут вдоль Z от 0 до H, ригель вдоль X от 0 до W_span; в углах короткие упругие связки.
        L_c = 1.0
        mp.add_node("BL", 0, 0, 0)
        mp.add_node("TL_C", 0, 0, H)
        mp.add_node("TL_B", 0, 0, H + L_c)
        mp.add_node("TR_B", W_span, 0, H + L_c)
        mp.add_node("TR_C", W_span, 0, H)
        mp.add_node("BR", W_span, 0, 0)
        mp.add_material("W", E=E, G=E / 2.6, nu=0.3, rho=0.0)
        mp.add_section("SC", A=1600.0, Iy=Ic, Iz=Ic, J=Ic)
        mp.add_section("SB", A=1600.0, Iy=Ib, Iz=Ib, J=Ib)
        mp.add_member("COL_L", "BL", "TL_C", "W", "SC")
        mp.add_member("COL_R", "BR", "TR_C", "W", "SC")
        mp.add_member("BEAM", "TL_B", "TR_B", "W", "SB")
        E_l = 1000.0
        I_l = k_theta * L_c / E_l
        mp.add_material("JL", E=E_l, G=E_l / 2.0, nu=0.3, rho=0.0)
        mp.add_section("JS", A=1e6, Iy=I_l, Iz=I_l, J=I_l)
        mp.add_member("J_L", "TL_C", "TL_B", "JL", "JS")
        mp.add_member("J_R", "TR_C", "TR_B", "JL", "JS")
        mp.def_support("BL", True, True, True, True, False, True)
        mp.def_support("BR", True, True, True, True, False, True)
        mp.add_node_load("TL_B", "FX", Fx, case="C")
        mp.add_load_combo("C", {"C": 1.0})
        mp.analyze_linear(check_stability=False)
        return abs(mp.nodes["TL_B"].DX["C"])

    sway_rigid = _portal_sway(1e10)
    ref_rigid = Fx * (H ** 3) / (6.0 * E * Ic) + Fx * (H ** 2) * W_span / (12.0 * E * Ib)
    err3_rigid = abs(sway_rigid - ref_rigid) / ref_rigid

    k_semi = 2.0e6
    sway_semi = _portal_sway(k_semi)
    ref_semi = ref_rigid + Fx * (H ** 2) / (2.0 * k_semi)
    err3_semi = abs(sway_semi - ref_semi) / ref_semi

    checks["portal_rigid"] = {"num": sway_rigid, "ref": ref_rigid, "rel_err": err3_rigid, "ok": err3_rigid < 0.015}
    checks["portal_semirigid"] = {
        "num": sway_semi, "ref": ref_semi, "rel_err": err3_semi,
        "ok": err3_semi < 0.015 and sway_semi > sway_rigid * 1.5,
    }
    return {"ok": all(v["ok"] for v in checks.values()), "checks": checks}
