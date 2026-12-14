"""Тесты внешнего адаптера CalculiX (`datum.fem.ccx`): C3D10, генератор `.inp`, парсер `.frd`/`.dat`."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from datum.doc.materials import WORKSHOP_CATALOG
from datum.fem.ccx import (
    CcxContactPair,
    CcxFastenerBeam,
    CcxTiePair,
    ccx_available,
    p2_to_c3d10,
    parse_ccx_dat,
    parse_ccx_frd,
    run_ccx,
    write_ccx_inp,
)
from datum.fem.model import Bar, Material
from datum.fem.orthotropic import OrthotropicMaterial
from datum.fem.solve import _pieces
from datum.tools.ops_check import fem_contact_solve


def test_p2_to_c3d10_positive_jacobian_and_exact_midedges():
    bar = Bar(length=20.0, width=10.0, thickness=4.0)
    mesh, _ = _pieces(bar, (2, 2, 2))
    nodes, elems = p2_to_c3d10(mesh)
    assert elems.shape[1] == 10
    assert elems.min() == 1 and elems.max() == len(nodes)

    # Проверяем положительный якобиан и точные середины всех 6 рёбер у каждого C3D10!
    e0 = elems - 1
    p0, p1, p2, p3 = nodes[e0[:, 0]], nodes[e0[:, 1]], nodes[e0[:, 2]], nodes[e0[:, 3]]
    vol6 = np.einsum("ij,ij->i", np.cross(p1 - p0, p2 - p0), p3 - p0)
    assert np.all(vol6 > 0.0)
    assert np.allclose(nodes[e0[:, 4]], 0.5 * (p0 + p1))
    assert np.allclose(nodes[e0[:, 5]], 0.5 * (p1 + p2))
    assert np.allclose(nodes[e0[:, 6]], 0.5 * (p0 + p2))
    assert np.allclose(nodes[e0[:, 7]], 0.5 * (p0 + p3))
    assert np.allclose(nodes[e0[:, 8]], 0.5 * (p1 + p3))
    assert np.allclose(nodes[e0[:, 9]], 0.5 * (p2 + p3))


def test_write_ccx_inp_orthotropic_contact_tie_and_pretension():
    bar = Bar(length=20.0, width=10.0, thickness=4.0)
    mesh, _ = _pieces(bar, (2, 2, 2))
    nodes, elems = p2_to_c3d10(mesh)
    mat = OrthotropicMaterial.from_timber(WORKSHOP_CATALOG["OREGON_PINE"], grain_dir="+X")

    inp = write_ccx_inp(
        nodes, elems, mat,
        fixed_nodes_1based=[1, 2, 3],
        nodal_loads=[(len(nodes), 3, -50.0)],
        surfaces={"S_SLAVE": [(1, "S1")], "S_MASTER": [(2, "S2")]},
        contacts=[CcxContactPair("DRY1", "S_SLAVE", "S_MASTER", friction_mu=0.35)],
        ties=[CcxTiePair("GLUE1", "S_SLAVE", "S_MASTER")],
        fasteners=[CcxFastenerBeam(
            "BOLT1", (10.0, 0.0, 2.0), (10.0, 0.0, -2.0),
            d_mm=4.0, E_mpa=205_000.0, preload_n=800.0,
            head_nodes=(1, 2), tip_nodes=(3, 4),
        )],
        buckle_modes=2,
    )
    assert "*ELEMENT, TYPE=C3D10" in inp
    assert "*ELASTIC, TYPE=ENGINEERING CONSTANTS" in inp
    assert "*ORIENTATION, NAME=ORI_1" in inp
    assert "*CONTACT PAIR, INTERACTION=INT_DRY1, TYPE=SURFACE TO SURFACE" in inp
    assert "*FRICTION" in inp
    assert "*TIE, NAME=GLUE1, ADJUST=YES" in inp
    assert "*SURFACE, NAME=SHEAD_1, TYPE=NODE" in inp
    assert "*SURFACE, NAME=STIP_1, TYPE=NODE" in inp
    assert "*COUPLING, CONSTRAINT NAME=CT_1" in inp
    assert "*PRE-TENSION SECTION" in inp
    assert "*BUCKLE" in inp


def test_parse_ccx_frd_and_dat_fixtures():
    frd_sample = (
        "    1C  datum_job\n"
        " -4  DISP        4    1\n"
        " -1         1 1.00000E-02-2.00000E-02-5.00000E-01\n"
        " -1         2 2.00000E-02 0.00000E+00-1.20000E+00\n"
        " -3\n"
        " -4  STRESS      6    1\n"
        " -1         1 1.00000E+01 0.00000E+00 0.00000E+00 0.00000E+00 0.00000E+00 0.00000E+00\n"
        " -1         2 0.00000E+00 0.00000E+00 0.00000E+00 5.00000E+00 0.00000E+00 0.00000E+00\n"
        " -3\n"
        " -4  CONTACT     4    1\n"
        " -5  COPEN       1    1    0    0\n"
        " -5  SLIP1       1    1    0    0\n"
        " -5  SLIP2       1    1    0    0\n"
        " -5  CPRESS      1    1    0    0\n"
        " -1         1 0.00000E+00 0.00000E+00 0.00000E+00 3.50000E+00\n"
        " -3\n"
        " -4  DISP        4    1\n"
        " -1         1 9.99999E+01 0.00000E+00 0.00000E+00\n"
        " -3\n"
    )
    res = parse_ccx_frd(frd_sample)
    assert list(res.node_ids) == [1, 2]
    assert res.max_displacement_mm == pytest.approx(np.hypot(0.02, 1.2), rel=1e-5)
    # Узел 1: чистое растяжение 10 МПа → Мизес = 10 МПа; узел 2: чистый сдвиг 5 МПа → Мизес = sqrt(3)*5 ≈ 8.660 МПа.
    assert res.von_mises[0] == pytest.approx(10.0, rel=1e-5)
    assert res.von_mises[1] == pytest.approx(np.sqrt(3.0) * 5.0, rel=1e-5)
    assert res.contact_pressure is not None and res.contact_pressure[0] == pytest.approx(3.5)

    dat_sample = (
        " total force (fx,fy,fz) for set NFIX and time  0.1000000E+01\n"
        "        0.000000E+00  1.250000E+01  5.000000E+01\n\n"
        "     B U C K L I N G   F A C T O R   O U T P U T\n"
        " MODE NO       BUCKLING FACTOR\n"
        "       1       3.4521000E+00\n"
        "       2       7.8120000E+00\n"
    )
    dat = parse_ccx_dat(dat_sample)
    assert dat["reactions_n"] == pytest.approx((0.0, 12.5, 50.0))
    assert dat["buckling_factors"] == pytest.approx((3.4521, 7.812))


async def test_fem_contact_solve_graceful_without_ccx(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DATUM_CCX", "")
    monkeypatch.setenv("PATH", "")
    out = await fem_contact_solve(project=str(tmp_path), part="Полка")
    assert out["ok"] is False and out["available"] is False
    assert "brew install calculix-ccx" in out["report"]


def test_parse_ccx_frd_multi_increment_static_and_ignores_buckle():
    """В многошаговом *STATIC, NLGEOM парсер берёт последний инкремент (t=1.0), а шаг *BUCKLE игнорирует."""
    frd_multi = (
        "    1C  nl_job\n"
        "    1PSTEP                         1           1           1\n"
        "  100CL  101 2.50000E-01           2                     1    1\n"
        " -4  DISP        4    1\n"
        " -1         1 0.00000E+00 0.00000E+00-2.50000E-01\n"
        " -3\n"
        "    1PSTEP                         1           2           1\n"
        "  100CL  101 1.00000E+00           2                     1    2\n"
        " -4  DISP        4    1\n"
        " -1         1 0.00000E+00 0.00000E+00-1.00000E+00\n"
        " -3\n"
        "    1PSTEP                         2           1           1\n"
        "  100CL  101 3.50000E+00           2                     3    1\n"
        " -4  DISP        4    1\n"
        " -1         1 0.00000E+00 0.00000E+00 9.90000E+01\n"
        " -3\n"
    )
    res = parse_ccx_frd(frd_multi)
    assert res.max_displacement_mm == pytest.approx(1.0, rel=1e-5)


async def test_fem_contact_solve_full_path_with_mocked_ccx(monkeypatch, tmp_path: Path):
    """Полный проход fem_contact_solve (включая tet_mesh(edge_relative=...) и normal_dir для фанеры)."""
    import datum.fem.ccx as ccx_mod
    from datum.fem.ccx import CcxResult

    (tmp_path / "datum.toml").write_text(
        'name = "ccx_test"\n[workshop]\ndomain = "workshop"\n', encoding="utf-8",
    )
    (tmp_path / "params").mkdir()
    (tmp_path / "params" / "base.yaml").write_text("", encoding="utf-8")
    (tmp_path / "parts").mkdir()
    # Вертикальный лист фанеры (толщина 18 мм по Y, длина 120 мм по X, высота 80 мм по Z).
    (tmp_path / "parts" / "panel.py").write_text(
        "from datum.build import Stock, part\n"
        "from datum.geom import box\n"
        "S = Stock('wood', 'Берёзовая фанера', 'Лист', {'длина': 120, 'ширина': 80, 'толщина': 18}, grain_dir='+X')\n"
        "@part('Стенка', stock=S)\n"
        "def wall():\n"
        "    return box(0, 120, 0, 18, 0, 80)\n",
        encoding="utf-8",
    )

    captured_inp: list[str] = []

    def fake_run_ccx(inp_text: str, **kwargs):
        captured_inp.append(inp_text)
        return CcxResult(
            node_ids=np.array([1, 2], dtype=np.int64),
            displacements=np.array([[0.0, 0.0, 0.0], [0.0, 0.0, -0.25]]),
            stresses=np.zeros((2, 6)),
            von_mises=np.array([1.0, 2.5]),
            max_displacement_mm=0.25,
            peak_vm_mpa=2.5,
            vm_p99_mpa=2.48,
            reactions_n=(0.0, 0.0, 50.0),
            ms=12.0,
        )

    monkeypatch.setattr(ccx_mod, "ccx_available", lambda: "/usr/bin/fake-ccx")
    monkeypatch.setattr(ccx_mod, "run_ccx", fake_run_ccx)
    out = await fem_contact_solve(project=str(tmp_path), part="Стенка", edge=0.2)
    assert out["ok"] is True, out
    assert out["max_displacement_mm"] == pytest.approx(0.25)
    assert len(captured_inp) == 1
    assert "*ELASTIC, TYPE=ENGINEERING CONSTANTS" in captured_inp[0]
    assert "*ORIENTATION, NAME=ORI_1" in captured_inp[0]


@pytest.mark.skipif(not ccx_available(), reason="CalculiX (ccx) не установлен в системе")
def test_live_ccx_uniaxial_tension_bar(tmp_path: Path):
    bar = Bar(length=40.0, width=10.0, thickness=4.0)
    mesh, _ = _pieces(bar, (4, 2, 2))
    nodes, elems = p2_to_c3d10(mesh)
    mat = Material(modulus=10_000.0, poisson=0.3, name="TEST")
    fix_n = np.where(np.isclose(nodes[:, 0], 0.0))[0] + 1
    load_n = np.where(np.isclose(nodes[:, 0], bar.length))[0] + 1
    loads = [(int(n), 1, 40.0 / len(load_n)) for n in load_n]
    inp = write_ccx_inp(nodes, elems, mat, fixed_nodes_1based=fix_n, nodal_loads=loads, nonlinear_geom=False)
    res = run_ccx(inp, cache_root=tmp_path)
    assert res.max_displacement_mm > 0.0
