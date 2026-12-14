"""3D-ортотропный линейно-упругий материал для древесины, фанеры и FDM-печати.

Свойства материала внутри не зашиваются: все модули и коэффициенты Пуассона
передаются явно (либо из записи `WorkshopMaterial` каталога `datum.doc.materials`).

Нотация Фойгта (инженерный сдвиг):
    σ = [σ_11, σ_22, σ_33, τ_23, τ_13, τ_12]ᵀ
    ε = [ε_11, ε_22, ε_33, γ_23, γ_13, γ_12]ᵀ, где γ_ij = 2·ε_ij.

При создании проверяется положительная определённость матрицы податливости S
(условие термодинамической устойчивости Лехницкого: все собственные значения S > 0).
Поворот тензора жёсткости в глобальный базис сборки выполняется точной матрицей Бонда.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from datum.doc.connections import axis_vector
from datum.doc.materials import WorkshopMaterial
from datum.fem.model import MODULUS_RANGE_MPA, FemError, Material

__all__ = ["OrthotropicMaterial", "bond_matrix"]


def _unit_basis(
    axis_1: tuple[float, float, float],
    axis_2: tuple[float, float, float] | None = None,
) -> np.ndarray:
    """Построить правую ортонормированную матрицу R = [e1, e2, e3] (столбцы — оси материала в глобале)."""
    e1 = np.asarray(axis_1, dtype=float)
    n1 = float(np.linalg.norm(e1))
    if e1.shape != (3,) or not np.all(np.isfinite(e1)) or n1 <= 1e-12:
        raise FemError(f"axis_1 должен быть ненулевым 3D-вектором, получено {axis_1!r}")
    e1 = e1 / n1

    if axis_2 is None:
        ref = np.array([0.0, 1.0, 0.0]) if abs(e1[1]) < 0.8 else np.array([1.0, 0.0, 0.0])
    else:
        ref = np.asarray(axis_2, dtype=float)
        if ref.shape != (3,) or not np.all(np.isfinite(ref)) or float(np.linalg.norm(ref)) <= 1e-12:
            raise FemError(f"axis_2 должен быть ненулевым 3D-вектором, получено {axis_2!r}")

    e2 = ref - float(np.dot(ref, e1)) * e1
    n2 = float(np.linalg.norm(e2))
    if n2 <= 1e-9:
        raise FemError("оси axis_1 и axis_2 коллинеарны — невозможно задать базис ортотропии")
    e2 = e2 / n2
    e3 = np.cross(e1, e2)
    return np.column_stack([e1, e2, e3])


def bond_matrix(R: np.ndarray) -> np.ndarray:
    """Матрица Бонда M_σ (6×6) поворота напряжений Фойгта из локального базиса в глобальный.

    Если σ_global = R · σ_local · Rᵀ, то в нотации Фойгта (xx, yy, zz, yz, xz, xy):
        σ_voigt_global = M_σ @ σ_voigt_local
        C_global = M_σ @ C_local @ M_σᵀ.
    """
    a = R  # столбцы R — локальные оси e1, e2, e3 в глобальных координатах
    # Порядок пар (i, j) для Voigt: 0:(0,0), 1:(1,1), 2:(2,2), 3:(1,2), 4:(0,2), 5:(0,1).
    pairs = ((0, 0), (1, 1), (2, 2), (1, 2), (0, 2), (0, 1))
    M = np.zeros((6, 6), dtype=float)
    for row, (i, j) in enumerate(pairs):
        for col, (p, q) in enumerate(pairs):
            if p == q:
                M[row, col] = a[i, p] * a[j, p]
            else:
                M[row, col] = a[i, p] * a[j, q] + a[i, q] * a[j, p]
    return M


@dataclass(frozen=True)
class OrthotropicMaterial:
    """Линейно-упругий 3D-ортотропный материал с произвольной ориентацией волокон/слоёв."""

    E_1: float
    E_2: float
    E_3: float
    nu_12: float
    nu_13: float
    nu_23: float
    G_12: float
    G_13: float
    G_23: float
    axis_1: tuple[float, float, float] = (1.0, 0.0, 0.0)
    axis_2: tuple[float, float, float] = (0.0, 1.0, 0.0)
    name: str = ""

    def __post_init__(self) -> None:
        lo, hi = MODULUS_RANGE_MPA
        for key in ("E_1", "E_2", "E_3", "G_12", "G_13", "G_23"):
            val = getattr(self, key)
            if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val) or not (lo <= val <= hi):
                raise FemError(
                    f"ортотропный модуль {key} = {val!r} МПа вне допустимого диапазона {lo:g}…{hi:g} МПа"
                )
        for key in ("nu_12", "nu_13", "nu_23"):
            val = getattr(self, key)
            if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val):
                raise FemError(f"коэффициент Пуассона {key} = {val!r} не является конечным числом")
        # Проверяем ортонормальность базиса и положительную определённость матрицы податливости S (Лехницкий).
        _unit_basis(self.axis_1, self.axis_2)
        S = self.compliance_local()
        eigvals = np.linalg.eigvalsh(S)
        if not np.all(np.isfinite(eigvals)) or float(eigvals.min()) <= 0.0:
            raise FemError(
                f"нарушено условие термодинамической устойчивости Лехницкого (матрица податливости S "
                f"не положительно определена, min λ = {float(eigvals.min()):.3e}): проверьте "
                f"согласованность модулей E_1/E_2/E_3 и коэффициентов Пуассона ν_12/ν_13/ν_23"
            )

    @property
    def modulus(self) -> float:
        """Характерный продольный модуль E_1 (МПа) — для оценок масштаба жёсткости связей."""
        return float(self.E_1)

    @property
    def poisson(self) -> float:
        """Главный коэффициент Пуассона ν_12."""
        return float(self.nu_12)

    def rotation_matrix(self) -> np.ndarray:
        """Матрица R (3×3): локальный базис материала → глобальный базис сборки."""
        return _unit_basis(self.axis_1, self.axis_2)

    def compliance_local(self) -> np.ndarray:
        """Симметричная матрица податливости S (6×6) в локальном базисе материала."""
        S = np.zeros((6, 6), dtype=float)
        S[0, 0] = 1.0 / self.E_1
        S[1, 1] = 1.0 / self.E_2
        S[2, 2] = 1.0 / self.E_3
        S[0, 1] = S[1, 0] = -self.nu_12 / self.E_1
        S[0, 2] = S[2, 0] = -self.nu_13 / self.E_1
        S[1, 2] = S[2, 1] = -self.nu_23 / self.E_2
        S[3, 3] = 1.0 / self.G_23
        S[4, 4] = 1.0 / self.G_13
        S[5, 5] = 1.0 / self.G_12
        return S

    def stiffness_local(self) -> np.ndarray:
        """Матрица жёсткости C_local = S⁻¹ (6×6) в локальных осях материала."""
        C = np.linalg.inv(self.compliance_local())
        return 0.5 * (C + C.T)

    def stiffness_voigt(self) -> np.ndarray:
        """Матрица жёсткости C_global (6×6) в глобальной системе координат (Voigt: xx, yy, zz, yz, xz, xy)."""
        M = bond_matrix(self.rotation_matrix())
        C_g = M @ self.stiffness_local() @ M.T
        return 0.5 * (C_g + C_g.T)

    def stress_from_strain(self, eps_3x3: np.ndarray) -> np.ndarray:
        """Вычислить тензор напряжений Коши (…×3×3) в глобальных координатах по тензору деформаций (…×3×3)."""
        C = self.stiffness_voigt()
        # Инженерный вектор Фойгта: [ε_xx, ε_yy, ε_zz, 2ε_yz, 2ε_xz, 2ε_xy].
        e_v = np.stack([
            eps_3x3[..., 0, 0],
            eps_3x3[..., 1, 1],
            eps_3x3[..., 2, 2],
            2.0 * eps_3x3[..., 1, 2],
            2.0 * eps_3x3[..., 0, 2],
            2.0 * eps_3x3[..., 0, 1],
        ], axis=-1)
        s_v = np.einsum("ij,...j->...i", C, e_v)
        sig = np.empty_like(eps_3x3, dtype=float)
        sig[..., 0, 0] = s_v[..., 0]
        sig[..., 1, 1] = s_v[..., 1]
        sig[..., 2, 2] = s_v[..., 2]
        sig[..., 1, 2] = sig[..., 2, 1] = s_v[..., 3]
        sig[..., 0, 2] = sig[..., 2, 0] = s_v[..., 4]
        sig[..., 0, 1] = sig[..., 1, 0] = s_v[..., 5]
        return sig

    def stress_in_material_axes(self, sig_global_3x3: np.ndarray) -> np.ndarray:
        """Повернуть тензор напряжений Коши из глобального базиса в локальные оси материала (1, 2, 3)."""
        R = self.rotation_matrix()
        return np.einsum("ia,...ab,bj->...ij", R.T, sig_global_3x3, R)

    @staticmethod
    def from_isotropic(material: Material) -> "OrthotropicMaterial":
        """Построить эквивалентный ортотропный материал по изотропному `Material`."""
        e = material.modulus
        nu = material.poisson
        g = material.shear_modulus
        return OrthotropicMaterial(
            E_1=e, E_2=e, E_3=e,
            nu_12=nu, nu_13=nu, nu_23=nu,
            G_12=g, G_13=g, G_23=g,
            name=material.name,
        )

    @staticmethod
    def from_transverse(
        *,
        E_xy: float,
        E_z: float,
        nu_xy: float,
        nu_xz: float,
        G_xz: float,
        print_up: str | tuple[float, float, float] = "+Z",
        name: str = "",
    ) -> "OrthotropicMaterial":
        """Трансверсально-изотропный материал для FDM-печати (плоскость слоя изотропна, ось Z — поперёк слоёв).

        Ось 3 совмещается с направлением роста слоёв `print_up`.
        """
        e3 = np.asarray(axis_vector(print_up), dtype=float)
        ref = np.array([1.0, 0.0, 0.0]) if abs(e3[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
        e1 = ref - float(np.dot(ref, e3)) * e3
        e1 = e1 / np.linalg.norm(e1)
        e2 = np.cross(e3, e1)
        g_xy = E_xy / (2.0 * (1.0 + nu_xy))
        return OrthotropicMaterial(
            E_1=E_xy, E_2=E_xy, E_3=E_z,
            nu_12=nu_xy, nu_13=nu_xz, nu_23=nu_xz,
            G_12=g_xy, G_13=G_xz, G_23=G_xz,
            axis_1=tuple(float(v) for v in e1),
            axis_2=tuple(float(v) for v in e2),
            name=name,
        )

    @staticmethod
    def from_timber(
        mat: WorkshopMaterial,
        *,
        grain_dir: str | tuple[float, float, float] = "+X",
        normal_dir: str | tuple[float, float, float] | None = None,
    ) -> "OrthotropicMaterial":
        """Построить 3D-ортотропный материал по записи породы `WorkshopMaterial`."""
        if mat.isotropic:
            return OrthotropicMaterial(
                E_1=mat.E_L, E_2=mat.E_L, E_3=mat.E_L,
                nu_12=mat.nu_LT, nu_13=mat.nu_LT, nu_23=mat.nu_LT,
                G_12=mat.G, G_13=mat.G, G_23=mat.G,
                name=mat.name,
            )
        e1 = np.asarray(axis_vector(grain_dir), dtype=float)
        if normal_dir is not None:
            # normal_dir — нормаль по толщине листа/доски (ось 3); ось 2 = e3 × e1 лежит в плоскости листа!
            e3_raw = np.asarray(axis_vector(normal_dir), dtype=float)
            e3 = e3_raw - float(np.dot(e3_raw, e1)) * e1
            if np.linalg.norm(e3) <= 1e-6:
                e2 = None
            else:
                e3 = e3 / np.linalg.norm(e3)
                e2 = np.cross(e3, e1)
                e2 = e2 / max(float(np.linalg.norm(e2)), 1e-12)
        else:
            e2 = None
        R = _unit_basis(tuple(float(v) for v in e1), tuple(float(v) for v in e2) if e2 is not None else None)

        e_l = mat.E_L
        e_t = mat.E_90
        g_lt = mat.G
        g_rt = mat.G_r if mat.G_r is not None else max(0.18 * mat.G, 50.0)
        # Для фанеры в плоскости листа (оси 1 и 2) модули E_L и E_90, а поперёк толщины (ось 3) — ниже.
        if mat.kind == "sheet_wood":
            e_3 = min(e_t, 0.25 * e_l)
            nu_12 = min(mat.nu_LT, 0.25)
            nu_13 = 0.20
            nu_23 = 0.20
            return OrthotropicMaterial(
                E_1=e_l, E_2=e_t, E_3=e_3,
                nu_12=nu_12, nu_13=nu_13, nu_23=nu_23,
                G_12=g_lt, G_13=g_rt, G_23=g_rt,
                axis_1=tuple(float(v) for v in R[:, 0]),
                axis_2=tuple(float(v) for v in R[:, 1]),
                name=mat.name,
            )
        # Массив дерева: трансверсально-изотропный поперёк волокон (E_2 = E_3 = E_90).
        # Гарантируем выполнение условия устойчивости ν_23 < 1 - 2·ν_12²·(E_90/E_L).
        nu_lt = mat.nu_LT
        nu_tt = min(0.42, 0.90 * (1.0 - 2.0 * (nu_lt ** 2) * (e_t / e_l)))
        return OrthotropicMaterial(
            E_1=e_l, E_2=e_t, E_3=e_t,
            nu_12=nu_lt, nu_13=nu_lt, nu_23=max(0.15, nu_tt),
            G_12=g_lt, G_13=g_lt, G_23=g_rt,
            axis_1=tuple(float(v) for v in R[:, 0]),
            axis_2=tuple(float(v) for v in R[:, 1]),
            name=mat.name,
        )
