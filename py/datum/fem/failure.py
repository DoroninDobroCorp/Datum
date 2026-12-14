"""Ортотропные критерии разрушения: Цай–Ву (Tsai–Wu) и раздельные моды отказа.

Для древесины, фанеры и послойной FDM-печати критерий Мизеса физически неверен:
прочность вдоль волокон/слоёв в 5–40 раз выше прочности на отрыв поперёк волокон.
Этот модуль вычисляет в каждой точке интегрирования (в локальных осях материала):
  * индекс и запас прочности по Цаю–Ву (решением квадратного уравнения A·R² + B·R − 1 = 0);
  * раздельные коэффициенты запаса по модам:
      - `растяжение_вдоль`,
      - `сжатие_вдоль`,
      - `отрыв_поперёк_слоёв_или_волокон`,
      - `межслойный_сдвиг`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from datum.doc.materials import WorkshopMaterial, k_mod_for_duration
from datum.fem.model import FemError, Material
from datum.fem.orthotropic import OrthotropicMaterial

__all__ = ["StrengthLimits", "FailureReport", "evaluate_orthotropic_failure"]


@dataclass(frozen=True)
class StrengthLimits:
    """Пределы прочности материала по главным осям (МПа, все положительные)."""

    Xt: float           # растяжение вдоль оси 1
    Xc: float           # сжатие вдоль оси 1
    Yt: float           # растяжение поперёк (ось 2)
    Yc: float           # сжатие поперёк (ось 2)
    Zt: float           # отрыв по оси 3 (поперёк волокон/слоёв)
    Zc: float           # смятие по оси 3
    S_12: float         # сдвиг в плоскости 1–2
    S_13: float         # сдвиг в плоскости 1–3
    S_23: float         # межслойный / поперечный сдвиг 2–3

    def __post_init__(self) -> None:
        for f in ("Xt", "Xc", "Yt", "Yc", "Zt", "Zc", "S_12", "S_13", "S_23"):
            v = getattr(self, f)
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v <= 0:
                raise FemError(f"предел прочности {f} должен быть > 0, получено {v!r}")

    @staticmethod
    def from_workshop_material(mat: WorkshopMaterial, service_duration: str = "long_term") -> "StrengthLimits":
        """Построить расчётные пределы прочности с учётом длительности нагрузки k_mod породы."""
        km = k_mod_for_duration(mat, service_duration)
        s_roll = km * (mat.f_vr if mat.f_vr is not None else mat.f_v)
        return StrengthLimits(
            Xt=km * mat.f_t0,
            Xc=km * mat.f_c0,
            Yt=km * (mat.f_t0 if mat.kind == "sheet_wood" else mat.f_t90),
            Yc=km * (mat.f_c0 if mat.kind == "sheet_wood" else mat.f_c90),
            Zt=km * mat.f_t90,
            Zc=km * mat.f_c90,
            S_12=km * mat.f_v,
            S_13=s_roll,
            S_23=s_roll,
        )

    @staticmethod
    def from_print_material(tensile_xy: float, tensile_z: float) -> "StrengthLimits":
        """Пределы прочности печатного пластика по паспортным MAT_TENSILE_XY и MAT_TENSILE_Z."""
        s_xy = float(tensile_xy)
        s_z = float(tensile_z)
        return StrengthLimits(
            Xt=s_xy, Xc=s_xy * 1.2,
            Yt=s_xy, Yc=s_xy * 1.2,
            Zt=s_z, Zc=s_xy * 1.2,
            S_12=s_xy * 0.58,
            S_13=s_z * 0.65,
            S_23=s_z * 0.65,
        )


@dataclass(frozen=True)
class FailureReport:
    """Итог ортотропного расчёта прочности по Цаю–Ву и по отдельным модам."""

    tsai_wu_max: float
    tsai_wu_p99: float
    tsai_wu_at: tuple[float, float, float]
    sf_tsai_wu: float
    sf_tsai_wu_p99: float
    sf_tension_long: float
    sf_compression_long: float
    sf_tension_trans: float
    sf_shear: float
    sf_min: float
    governing_mode: str
    peak_at: tuple[float, float, float]


def evaluate_orthotropic_failure(
    sig_global_3x3: np.ndarray,
    points: np.ndarray,
    material: Material | OrthotropicMaterial,
    limits: StrengthLimits,
    *,
    exclude_points: np.ndarray | None = None,
    exclude_radius: float = 0.0,
) -> FailureReport:
    """Оценить индекс Цая–Ву и раздельные запасы по модам на массиве точек интегрирования.

    `sig_global_3x3`: массив `(N, 3, 3)` (или `(E, Q, 3, 3)`) напряжений Коши в МПа;
    `points`: координаты тех же точек `(N, 3)` (или `(E, Q, 3)`) в мм.
    """
    sig = np.asarray(sig_global_3x3, dtype=float).reshape(-1, 3, 3)
    pts = np.asarray(points, dtype=float).reshape(-1, 3)
    if sig.shape[0] != pts.shape[0] or sig.shape[0] == 0:
        raise FemError("несогласованные размеры массива напряжений и координат точек")

    if isinstance(material, OrthotropicMaterial):
        sig_loc = material.stress_in_material_axes(sig)
    else:
        sig_loc = sig

    # Опциональный фильтр сингулярностей вблизи острых углов / зон опоры.
    mask = np.ones(sig_loc.shape[0], dtype=bool)
    if exclude_points is not None and exclude_radius > 0 and len(exclude_points):
        from scipy.spatial import cKDTree

        d, _ = cKDTree(np.asarray(exclude_points, dtype=float).reshape(-1, 3)).query(pts)
        cand = d > exclude_radius
        if cand.any():
            mask = cand

    s = sig_loc[mask]
    p = pts[mask]

    s1 = s[:, 0, 0]
    s2 = s[:, 1, 1]
    s3 = s[:, 2, 2]
    t23 = s[:, 1, 2]
    t13 = s[:, 0, 2]
    t12 = s[:, 0, 1]

    # Коэффициенты тензора Цая–Ву (интерактивные члены F_ij = -0.5 * sqrt(F_ii * F_jj) — стандартная форма).
    F1 = 1.0 / limits.Xt - 1.0 / limits.Xc
    F2 = 1.0 / limits.Yt - 1.0 / limits.Yc
    F3 = 1.0 / limits.Zt - 1.0 / limits.Zc
    F11 = 1.0 / (limits.Xt * limits.Xc)
    F22 = 1.0 / (limits.Yt * limits.Yc)
    F33 = 1.0 / (limits.Zt * limits.Zc)
    F44 = 1.0 / (limits.S_23 ** 2)
    F55 = 1.0 / (limits.S_13 ** 2)
    F66 = 1.0 / (limits.S_12 ** 2)
    F12 = -0.5 * math.sqrt(F11 * F22)
    F13 = -0.5 * math.sqrt(F11 * F33)
    F23 = -0.5 * math.sqrt(F22 * F33)

    A = (
        F11 * s1 * s1 + F22 * s2 * s2 + F33 * s3 * s3
        + 2.0 * F12 * s1 * s2 + 2.0 * F13 * s1 * s3 + 2.0 * F23 * s2 * s3
        + F44 * t23 * t23 + F55 * t13 * t13 + F66 * t12 * t12
    )
    B = F1 * s1 + F2 * s2 + F3 * s3
    fi = A + B  # индекс Цая–Ву: >= 1.0 означает разрушение

    # Точный и численно устойчивый положительный корень A·R² + B·R - 1 = 0:
    # при B >= 0: R = 2 / (B + sqrt(B² + 4A)) — без потери значимости при A → 0 (даёт ровно 1/B);
    # при B < 0:  R = (-B + sqrt(B² + 4A)) / (2A) при A > 0, иначе ∞.
    A_clean = np.maximum(A, 0.0)
    disc = np.maximum(B * B + 4.0 * A_clean, 0.0)
    sqrt_disc = np.sqrt(disc)
    r_pos_b = np.where((B + sqrt_disc) > 1e-18, 2.0 / np.maximum(B + sqrt_disc, 1e-18), np.inf)
    r_neg_b = np.where(A_clean > 1e-18, (-B + sqrt_disc) / np.maximum(2.0 * A_clean, 1e-18), np.inf)
    R_arr = np.where(B >= 0.0, r_pos_b, r_neg_b)
    R_arr = np.where((A_clean <= 1e-18) & (B <= 1e-12), np.inf, R_arr)

    idx_tw = int(np.argmin(R_arr)) if np.any(np.isfinite(R_arr)) else int(np.argmax(fi))
    tw_max = float(np.max(fi))
    tw_p99 = float(np.percentile(fi, 99))
    sf_tw = float(np.min(R_arr))
    sf_tw_p99 = float(np.percentile(R_arr[np.isfinite(R_arr)], 1)) if np.any(np.isfinite(R_arr)) else float("inf")
    tw_at = tuple(float(v) for v in p[idx_tw])

    # Раздельные запасы по модам (берём 99-й процентиль нагрузки или пик — здесь пик по отфильтрованной области).
    def _mode_sf(stress_arr: np.ndarray, allow: float) -> tuple[float, int]:
        m_val = float(np.max(stress_arr))
        if m_val <= 1e-12:
            return float("inf"), 0
        return allow / m_val, int(np.argmax(stress_arr))

    sf_t_long, idx_tl = _mode_sf(np.maximum(s1, 0.0), limits.Xt)
    sf_c_long, idx_cl = _mode_sf(np.maximum(-s1, 0.0), limits.Xc)
    # Отрыв поперёк слоёв/волокон: максимум из σ_2/Yt и σ_3/Zt.
    trans_ratio = np.maximum(np.maximum(s2, 0.0) / limits.Yt, np.maximum(s3, 0.0) / limits.Zt)
    tr_max = float(np.max(trans_ratio))
    sf_t_trans = (1.0 / tr_max) if tr_max > 1e-12 else float("inf")
    idx_tt = int(np.argmax(trans_ratio))

    shear_ratio = np.maximum.reduce([
        np.abs(t12) / limits.S_12,
        np.abs(t13) / limits.S_13,
        np.abs(t23) / limits.S_23,
    ])
    sh_max = float(np.max(shear_ratio))
    sf_sh = (1.0 / sh_max) if sh_max > 1e-12 else float("inf")
    idx_sh = int(np.argmax(shear_ratio))

    modes = [
        (sf_t_long, "растяжение_вдоль", tuple(float(v) for v in p[idx_tl])),
        (sf_c_long, "сжатие_вдоль", tuple(float(v) for v in p[idx_cl])),
        (sf_t_trans, "отрыв_поперёк_слоёв_или_волокон", tuple(float(v) for v in p[idx_tt])),
        (sf_sh, "межслойный_сдвиг", tuple(float(v) for v in p[idx_sh])),
        (sf_tw, "критерий_Цая_Ву", tw_at),
    ]
    sf_min, gov_mode, peak_at = min(modes, key=lambda item: item[0])

    return FailureReport(
        tsai_wu_max=tw_max,
        tsai_wu_p99=tw_p99,
        tsai_wu_at=tw_at,
        sf_tsai_wu=sf_tw,
        sf_tsai_wu_p99=sf_tw_p99,
        sf_tension_long=sf_t_long,
        sf_compression_long=sf_c_long,
        sf_tension_trans=sf_t_trans,
        sf_shear=sf_sh,
        sf_min=sf_min,
        governing_mode=gov_mode,
        peak_at=peak_at,
    )
