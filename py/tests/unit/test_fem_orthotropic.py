"""Тесты ортотропного 3D МКЭ (Уровень 3А): эквивалентность, 25× анизотропия, Цай–Ву, connection_ties."""

from __future__ import annotations

import numpy as np
import pytest

from datum.doc.connections import Connection, FastenerSpec
from datum.doc.materials import WORKSHOP_CATALOG
from datum.fem.failure import StrengthLimits, evaluate_orthotropic_failure
from datum.fem.loads import connection_ties
from datum.fem.model import Bar, FemError, Material
from datum.fem.orthotropic import OrthotropicMaterial
from datum.fem.solve import _pieces, pure_bending, tension, tip_load
from datum.fem.verify import patch_test


def test_orthotropic_matches_isotropic_to_1e12():
    """Критерий приёмки: при E1=E2=E3 и G=E/(2(1+ν)) ортотропия совпадает с изотропией до 1e-12."""
    from datum.fem.solve import _stiffness

    bar = Bar(length=40.0, width=10.0, thickness=2.0)
    iso = Material(modulus=3000.0, poisson=0.35, name="ISO")
    ortho = OrthotropicMaterial.from_isotropic(iso)

    _, basis = _pieces(bar, (4, 2, 2))
    k_iso = _stiffness(basis, iso).toarray()
    k_ort = _stiffness(basis, ortho).toarray()
    assert float(np.max(np.abs(k_ort - k_iso)) / np.max(np.abs(k_iso))) < 1e-12

    s_t_iso = tension(bar, iso, stress=5.0, divisions=(4, 2, 2))
    s_t_ort = tension(bar, ortho, stress=5.0, divisions=(4, 2, 2))
    assert np.allclose(s_t_ort.u, s_t_iso.u, rtol=1e-12, atol=1e-12)

    s_b_iso = pure_bending(bar, iso, moment=100.0, divisions=(4, 2, 2))
    s_b_ort = pure_bending(bar, ortho, moment=100.0, divisions=(4, 2, 2))
    assert np.allclose(s_b_ort.u, s_b_iso.u, rtol=1e-10, atol=1e-10)

    s_tip_iso = tip_load(bar, iso, force=5.0, divisions=(6, 2, 2))
    s_tip_ort = tip_load(bar, ortho, force=5.0, divisions=(6, 2, 2))
    assert float(np.max(np.abs(s_tip_ort.u - s_tip_iso.u)) / np.max(np.abs(s_tip_iso.u))) < 1e-9


def test_anisotropy_25x_elongation_and_orthotropic_patch_test():
    """Брус, растянутый вдоль E_L=10000 МПа vs поперёк E_T=400 МПа, даёт ровно 25× разницу удлинения."""
    bar = Bar(length=40.0, width=10.0, thickness=4.0)
    # Волокна вдоль X (E_L = 10000 вдоль оси растяжения X).
    along = OrthotropicMaterial(
        E_1=10_000.0, E_2=400.0, E_3=400.0,
        nu_12=0.35, nu_13=0.35, nu_23=0.30,
        G_12=600.0, G_13=600.0, G_23=150.0,
        axis_1=(1.0, 0.0, 0.0), axis_2=(0.0, 1.0, 0.0),
        name="вдоль волокон",
    )
    # Волокна вдоль Y (значит вдоль X действует поперёк волокон E_T = 400 МПа!).
    across = OrthotropicMaterial(
        E_1=10_000.0, E_2=400.0, E_3=400.0,
        nu_12=0.35, nu_13=0.35, nu_23=0.30,
        G_12=600.0, G_13=600.0, G_23=150.0,
        axis_1=(0.0, 1.0, 0.0), axis_2=(1.0, 0.0, 0.0),
        name="поперёк волокон",
    )

    sol_along = tension(bar, along, stress=1.0, divisions=(4, 2, 2))
    sol_across = tension(bar, across, stress=1.0, divisions=(4, 2, 2))
    du_along = float(sol_along.at_face(0, bar.length, 0).mean())
    du_across = float(sol_across.at_face(0, bar.length, 0).mean())

    assert du_along == pytest.approx(1.0 * 40.0 / 10_000.0, rel=1e-9)
    assert du_across == pytest.approx(1.0 * 40.0 / 400.0, rel=1e-9)
    assert du_across / du_along == pytest.approx(25.0, rel=1e-9)

    # Тест заплаты на ортотропном материале (вдоль оси 1 и поперёк — ось 2).
    mesh, _ = _pieces(bar, (4, 2, 2))
    ver = patch_test(mesh, along)
    assert ver.ok, ver.report()
    ver2 = patch_test(mesh, across)
    assert ver2.ok, ver2.report()


def test_lekhnitskii_stability_rejects_unphysical_poisson():
    with pytest.raises(FemError, match="Лехницкого"):
        OrthotropicMaterial(
            E_1=10_000.0, E_2=400.0, E_3=400.0,
            nu_12=0.95, nu_13=0.95, nu_23=0.95,
            G_12=600.0, G_13=600.0, G_23=150.0,
        )


def test_tsai_wu_catches_weak_transverse_wood_tension():
    pine = WORKSHOP_CATALOG["PINE_COMMON"]
    mat = OrthotropicMaterial.from_timber(pine, grain_dir="+X")
    limits = StrengthLimits.from_workshop_material(pine, service_duration="long_term")

    pts = np.array([[0.0, 0.0, 0.0], [10.0, 0.0, 0.0]])
    # 5 МПа вдоль волокон (X) — безопасно для сосны (f_t,0,d = 0.7 * 11 = 7.7 МПа).
    sig_long = np.zeros((2, 3, 3))
    sig_long[:, 0, 0] = 5.0
    rep_long = evaluate_orthotropic_failure(sig_long, pts, mat, limits)
    assert rep_long.sf_min > 1.4
    assert rep_long.tsai_wu_max < 1.0

    # Всего 0.5 МПа поперёк волокон (Z) — РАЗРЫВ сосны (f_t,90,d = 0.7 * 0.35 = 0.245 МПа)!
    sig_trans = np.zeros((2, 3, 3))
    sig_trans[:, 2, 2] = 0.5
    rep_trans = evaluate_orthotropic_failure(sig_trans, pts, mat, limits)
    assert rep_trans.sf_min < 0.6
    assert rep_trans.tsai_wu_max > 1.0
    assert rep_trans.governing_mode == "отрыв_поперёк_слоёв_или_волокон"


def test_connection_ties_localizes_springs_to_fastener_zones():
    """Локальные связи connection_ties связывают только узлы у шурупа с суммарной жёсткостью K_ser."""
    from skfem import MeshTet

    # Две соприкасающиеся пластины (отдельные связные куски) длиной 100 мм: z∈[0,10] и z∈[10,20].
    m1 = MeshTet.init_tensor(np.linspace(0, 100, 11), np.linspace(0, 20, 3), np.linspace(0, 10, 2))
    m2 = MeshTet.init_tensor(np.linspace(0, 100, 11), np.linspace(0, 20, 3), np.linspace(10, 20, 2))
    p = np.hstack([m1.p, m2.p])
    t = np.hstack([m1.t, m2.t + m1.p.shape[1]])
    mesh = MeshTet(p, t)

    conn = Connection(
        id="screw_left", kind="screw", against="bottom", part="top", axis="-Z",
        positions=((15.0, 10.0, 20.0),),
        fastener=FastenerSpec(label="Шуруп 4×30", d_outer_mm=4.0, length_mm=30.0, head_d_mm=8.0),
    )
    pairs, k_arr = connection_ties(mesh, [conn], gap=0.5, k_ser_by_id={"screw_left": 1800.0})
    assert len(pairs) > 0
    # Суммарная жёсткость локальных пружин вокруг шурупа равна K_ser = 1800 Н/мм!
    assert float(k_arr.sum()) == pytest.approx(1800.0, rel=1e-9)
    # И узлы на правом краю (x > 40) НЕ склеены!
    mid_x = 0.5 * (mesh.p[0, pairs[:, 0]] + mesh.p[0, pairs[:, 1]])
    assert float(mid_x.max()) < 40.0


def test_from_timber_sheet_normal_dir_maps_to_axis3():
    """Для горизонтального листа фанеры normal_dir='+Z' должен соответствовать оси 3 (по толщине),
    а ось 2 должна лежать в плоскости листа (Y) с плоскостным модулем E_90."""
    ply = WORKSHOP_CATALOG["BIRCH_PLYWOOD"]
    mat = OrthotropicMaterial.from_timber(ply, grain_dir="+X", normal_dir="+Z")
    assert np.allclose(mat.axis_1, (1.0, 0.0, 0.0))
    assert abs(float(np.dot(mat.axis_2, (0.0, 0.0, 1.0)))) < 1e-6  # ось 2 в плоскости XY
    assert mat.E_2 == pytest.approx(ply.E_90)
    assert mat.E_3 <= min(ply.E_90, 0.25 * ply.E_L) + 1e-6


def test_tsai_wu_hydrostatic_tension_no_catastrophic_cancellation():
    """При пропорциональном всестороннем растяжении (A = 0, B > 0) запас Цая–Ву равен 1/B, а не 0.0."""
    lim = StrengthLimits(Xt=10.0, Xc=20.0, Yt=10.0, Yc=20.0, Zt=10.0, Zc=20.0, S_12=5.0, S_13=5.0, S_23=5.0)
    s_iso = np.zeros((1, 3, 3))
    s_iso[0, 0, 0] = s_iso[0, 1, 1] = s_iso[0, 2, 2] = 1.0
    pts = np.array([[0.0, 0.0, 0.0]])
    rep = evaluate_orthotropic_failure(s_iso, pts, np.eye(3), lim)
    # B = 3 * (1/10 - 1/20) = 0.15 -> точный R = 1/0.15 = 6.6667.
    assert rep.sf_tsai_wu == pytest.approx(1.0 / 0.15, rel=1e-4)
