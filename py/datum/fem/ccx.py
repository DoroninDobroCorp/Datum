"""Внешний CLI-адаптер CalculiX CrunchiX (`ccx`) для нелинейного 3D-контакта и преднатяга (Уровень 3Б).

CalculiX распространяется под GPL-2.0, поэтому он НИКОГДА не включается в
`pyproject.toml` и подключается строго как необязательный внешний процесс
через `subprocess` (по образцу `ElegooSlicer` в `datum/io/slicer.py`). При
отсутствии бинарника в системе Datum вежливо сообщает команду установки
(`brew install calculix-ccx` / `apt install calculix-ccx`) и продолжает работу
на решателях Уровней 1–3А.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from datum.fem.model import FemError, Material
from datum.fem.orthotropic import OrthotropicMaterial

__all__ = [
    "CcxContactPair",
    "CcxTiePair",
    "CcxFastenerBeam",
    "CcxResult",
    "ccx_available",
    "p2_to_c3d10",
    "write_ccx_inp",
    "parse_ccx_frd",
    "parse_ccx_dat",
    "run_ccx",
]


@dataclass(frozen=True)
class CcxContactPair:
    """Односторонний сухой контакт с трением между двумя поверхностями (`*CONTACT PAIR`)."""

    name: str
    slave_surface: str
    master_surface: str
    friction_mu: float = 0.35
    normal_stiffness_mpa_mm: float = 5000.0     # линейный штраф PRESSURE-OVERCLOSURE=LINEAR


@dataclass(frozen=True)
class CcxTiePair:
    """Жёсткая склейка поверхностей в зоне объявленного клея (`*TIE, ADJUST=YES`)."""

    name: str
    slave_surface: str
    master_surface: str


@dataclass(frozen=True)
class CcxFastenerBeam:
    """Болт/шуруп в виде балочного элемента B32 со связями и опциональным преднатягом."""

    name: str
    start_xyz: tuple[float, float, float]
    end_xyz: tuple[float, float, float]
    d_mm: float
    E_mpa: float
    nu: float = 0.30
    preload_n: float | None = None
    head_nodes: tuple[int, ...] = ()
    tip_nodes: tuple[int, ...] = ()


@dataclass(frozen=True)
class CcxResult:
    """Разобранные результаты расчёта CalculiX из `.frd` и `.dat`."""

    node_ids: np.ndarray                        # (N,) 1-based номера узлов
    displacements: np.ndarray                   # (N, 3) [ux, uy, uz], мм
    stresses: np.ndarray                        # (N, 6) [sxx, syy, szz, sxy, syz, szx], МПа
    von_mises: np.ndarray                       # (N,) МПа
    contact_pressure: np.ndarray | None = None  # (N,) нормальное давление контакта, МПа
    max_displacement_mm: float = 0.0
    peak_vm_mpa: float = 0.0
    vm_p99_mpa: float = 0.0
    buckling_factors: tuple[float, ...] = ()
    reactions_n: tuple[float, float, float] | None = None
    work_dir: str = ""
    ms: float = 0.0
    glb_path: str = ""


def ccx_available() -> str | None:
    """Найти внешний бинарник CalculiX (`DATUM_CCX` или `PATH`). None — не установлен."""
    env = os.environ.get("DATUM_CCX", "").strip()
    if env:
        p = Path(env)
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
        found = shutil.which(env)
        if found:
            return found
    for name in ("ccx", "ccx_2.22", "ccx_2.21", "ccx_2.20"):
        found = shutil.which(name)
        if found:
            return found
    return None


def p2_to_c3d10(mesh) -> tuple[np.ndarray, np.ndarray]:
    """Преобразовать тетраэдральную сетку `skfem.MeshTet` в 10-узловые элементы CalculiX `C3D10`.

    Нумерация узлов C3D10 (1-based для `.inp`):
      1..4 — вершины тетраэдра с положительным якобианом (p1-p0)×(p2-p0)·(p3-p0) > 0;
      5 — середина (1,2), 6 — (2,3), 7 — (1,3), 8 — (1,4), 9 — (2,4), 10 — (3,4).
    Если якобиан элемента отрицателен, меняем местами вершины (1, 2) и
    соответствующие середины рёбер (4↔6 и 8↔9) в 0-based индексации `ElementTetP2`.

    Возвращает `(nodes_xyz: (N, 3) float64, elements_1based: (E, 10) int64)`.
    """
    from skfem import Basis, ElementTetP2

    basis = Basis(mesh, ElementTetP2())
    nodes = basis.doflocs.T.copy()                       # (N, 3)
    elems = basis.element_dofs.T.copy()                  # (E, 10), 0-based

    # Проверяем знак якобиана каждого тетраэдра.
    p0 = nodes[elems[:, 0]]
    p1 = nodes[elems[:, 1]]
    p2 = nodes[elems[:, 2]]
    p3 = nodes[elems[:, 3]]
    vol6 = np.einsum("ij,ij->i", np.cross(p1 - p0, p2 - p0), p3 - p0)
    neg = vol6 < 0.0
    if np.any(neg):
        # Swap vertices 1 <-> 2; mid-edges: (0,1)=4 <-> (0,2)=6, (1,3)=8 <-> (2,3)=9; (1,2)=5 & (0,3)=7 unchanged.
        e_neg = elems[neg].copy()
        elems[neg, 1] = e_neg[:, 2]
        elems[neg, 2] = e_neg[:, 1]
        elems[neg, 4] = e_neg[:, 6]
        elems[neg, 6] = e_neg[:, 4]
        elems[neg, 8] = e_neg[:, 9]
        elems[neg, 9] = e_neg[:, 8]

    return nodes, elems + 1                              # CalculiX использует 1-based индексы


def write_ccx_inp(
    nodes_xyz: np.ndarray,
    c3d10_elems: np.ndarray,
    material: Material | OrthotropicMaterial,
    *,
    fixed_nodes_1based: list[int] | np.ndarray,
    nodal_loads: list[tuple[int, int, float]],           # (node_1based, dof 1..3, force_n)
    element_sets: dict[str, list[int]] | None = None,
    materials_by_set: dict[str, Material | OrthotropicMaterial] | None = None,
    surfaces: dict[str, list[tuple[int, str]]] | None = None,  # name -> [(elem_1based, "S1".."S4")]
    contacts: list[CcxContactPair] | None = None,
    ties: list[CcxTiePair] | None = None,
    fasteners: list[CcxFastenerBeam] | None = None,
    buckle_modes: int = 0,
    nonlinear_geom: bool = True,
) -> str:
    """Сгенерировать входной файл CalculiX `.inp` (C3D10, ортотропия, сухой контакт, преднатяг)."""
    lines: list[str] = [
        "** Datum -> CalculiX CrunchiX (.inp)",
        "** Единицы: мм, Н, МПа (1 МПа = 1 Н/мм²)",
        "*NODE, NSET=NALL",
    ]
    for nid, (x, y, z) in enumerate(nodes_xyz, start=1):
        lines.append(f"{nid}, {x:.8g}, {y:.8g}, {z:.8g}")

    # Элементы C3D10.
    lines.append("*ELEMENT, TYPE=C3D10, ELSET=EALL")
    for eid, conn in enumerate(c3d10_elems, start=1):
        lines.append(f"{eid}, " + ", ".join(str(int(n)) for n in conn))

    # Наборы элементов по деталям.
    elsets = element_sets or {"EALL": list(range(1, len(c3d10_elems) + 1))}
    for sname, eids in elsets.items():
        if sname == "EALL":
            continue
        lines.append(f"*ELSET, ELSET={sname}")
        for i in range(0, len(eids), 12):
            lines.append(", ".join(str(int(e)) for e in eids[i:i + 12]))

    # Материалы и ориентации.
    mat_map = materials_by_set or {"EALL": material}
    for idx, (sname, mat) in enumerate(mat_map.items(), start=1):
        mname = f"MAT_{idx}"
        lines.append(f"*MATERIAL, NAME={mname}")
        if isinstance(mat, OrthotropicMaterial):
            R = mat.rotation_matrix()
            oname = f"ORI_{idx}"
            lines.append(f"*ELASTIC, TYPE=ENGINEERING CONSTANTS")
            lines.append(
                f"{mat.E_1:.6g}, {mat.E_2:.6g}, {mat.E_3:.6g}, "
                f"{mat.nu_12:.6g}, {mat.nu_13:.6g}, {mat.nu_23:.6g}, "
                f"{mat.G_12:.6g}, {mat.G_13:.6g}"
            )
            lines.append(f"{mat.G_23:.6g}")
            e1, e2 = R[:, 0], R[:, 1]
            lines.append(f"*ORIENTATION, NAME={oname}")
            lines.append(f"{e1[0]:.8g}, {e1[1]:.8g}, {e1[2]:.8g}, {e2[0]:.8g}, {e2[1]:.8g}, {e2[2]:.8g}")
            lines.append(f"*SOLID SECTION, ELSET={sname}, MATERIAL={mname}, ORIENTATION={oname}")
        else:
            lines.append("*ELASTIC, TYPE=ISOTROPIC")
            lines.append(f"{mat.modulus:.6g}, {mat.poisson:.6g}")
            lines.append(f"*SOLID SECTION, ELSET={sname}, MATERIAL={mname}")

    # Поверхности для контактов и склеек.
    for surf_name, faces in (surfaces or {}).items():
        lines.append(f"*SURFACE, NAME={surf_name}, TYPE=ELEMENT")
        for eid, face_tag in faces:
            lines.append(f"{int(eid)}, {face_tag}")

    # Односторонние сухие контакты с трением.
    for cp in (contacts or []):
        iname = f"INT_{cp.name}"
        lines.append(f"*SURFACE INTERACTION, NAME={iname}")
        lines.append("*SURFACE BEHAVIOR, PRESSURE-OVERCLOSURE=LINEAR")
        lines.append(f"{cp.normal_stiffness_mpa_mm:.6g}")
        if cp.friction_mu > 0:
            lines.append("*FRICTION")
            lines.append(f"{cp.friction_mu:.4g}, 1000.0")
        lines.append(f"*CONTACT PAIR, INTERACTION={iname}, TYPE=SURFACE TO SURFACE")
        lines.append(f"{cp.slave_surface}, {cp.master_surface}")

    # Клеевые стыки (*TIE).
    for tp in (ties or []):
        lines.append(f"*TIE, NAME={tp.name}, ADJUST=YES")
        lines.append(f"{tp.slave_surface}, {tp.master_surface}")

    # Балочные элементы метизов (B32) и преднатяг (*PRE-TENSION SECTION).
    next_nid = len(nodes_xyz) + 1
    next_eid = len(c3d10_elems) + 1
    pretension_loads: list[tuple[int, float]] = []
    for fi, fb in enumerate(fasteners or [], start=1):
        n1, n2, n3 = next_nid, next_nid + 1, next_nid + 2
        next_nid += 3
        p0 = np.asarray(fb.start_xyz, dtype=float)
        p1 = np.asarray(fb.end_xyz, dtype=float)
        pm = 0.5 * (p0 + p1)
        lines.append("*NODE")
        lines.append(f"{n1}, {p0[0]:.8g}, {p0[1]:.8g}, {p0[2]:.8g}")
        lines.append(f"{n2}, {pm[0]:.8g}, {pm[1]:.8g}, {pm[2]:.8g}")
        lines.append(f"{n3}, {p1[0]:.8g}, {p1[1]:.8g}, {p1[2]:.8g}")
        beid = next_eid
        next_eid += 1
        bset = f"BOLT_{fi}"
        bmat = f"BMAT_{fi}"
        lines.append(f"*ELEMENT, TYPE=B32, ELSET={bset}")
        lines.append(f"{beid}, {n1}, {n2}, {n3}")
        lines.append(f"*MATERIAL, NAME={bmat}")
        lines.append("*ELASTIC, TYPE=ISOTROPIC")
        lines.append(f"{fb.E_mpa:.6g}, {fb.nu:.6g}")
        dv = p1 - p0
        dn = dv / max(float(np.linalg.norm(dv)), 1e-12)
        ref_v = np.array([0.0, 0.0, 1.0]) if abs(dn[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
        n1_dir = np.cross(dn, ref_v)
        n1_dir = n1_dir / max(float(np.linalg.norm(n1_dir)), 1e-12)
        lines.append(f"*BEAM SECTION, ELSET={bset}, MATERIAL={bmat}, SECTION=CIRC")
        lines.append(f"{fb.d_mm / 2.0:.6g}, {fb.d_mm / 2.0:.6g}")
        lines.append(f"{n1_dir[0]:.8g}, {n1_dir[1]:.8g}, {n1_dir[2]:.8g}")
        if fb.head_nodes:
            h_list = [int(k) for k in fb.head_nodes]
            lines.append(f"*NSET, NSET=BHEAD_{fi}")
            for i in range(0, len(h_list), 12):
                lines.append(", ".join(str(k) for k in h_list[i:i + 12]))
            lines.append(f"*SURFACE, NAME=SHEAD_{fi}, TYPE=NODE")
            lines.append(f"BHEAD_{fi}")
            lines.append(f"*COUPLING, CONSTRAINT NAME=CH_{fi}, REF NODE={n1}, SURFACE=SHEAD_{fi}")
            lines.append("*DISTRIBUTING")
            lines.append("1, 3")
        if fb.tip_nodes:
            t_list = [int(k) for k in fb.tip_nodes]
            lines.append(f"*NSET, NSET=BTIP_{fi}")
            for i in range(0, len(t_list), 12):
                lines.append(", ".join(str(k) for k in t_list[i:i + 12]))
            lines.append(f"*SURFACE, NAME=STIP_{fi}, TYPE=NODE")
            lines.append(f"BTIP_{fi}")
            lines.append(f"*COUPLING, CONSTRAINT NAME=CT_{fi}, REF NODE={n3}, SURFACE=STIP_{fi}")
            lines.append("*DISTRIBUTING")
            lines.append("1, 3")
        if fb.preload_n is not None and fb.preload_n > 0:
            pt_node = next_nid
            next_nid += 1
            lines.append("*NODE")
            lines.append(f"{pt_node}, {pm[0]:.8g}, {pm[1]:.8g}, {pm[2]:.8g}")
            lines.append(f"*PRE-TENSION SECTION, NODE={pt_node}, ELEMENT={beid}")
            lines.append(f"{dn[0]:.8g}, {dn[1]:.8g}, {dn[2]:.8g}")
            pretension_loads.append((pt_node, float(fb.preload_n)))

    # Закрепления.
    lines.append("*NSET, NSET=NFIX")
    fix_list = [int(n) for n in np.unique(np.asarray(fixed_nodes_1based, dtype=np.int64))]
    for i in range(0, len(fix_list), 12):
        lines.append(", ".join(str(n) for n in fix_list[i:i + 12]))

    # Шаг статического расчёта.
    nl = ", NLGEOM" if (nonlinear_geom and (contacts or pretension_loads)) else ""
    lines.append(f"*STEP{nl}")
    lines.append("*STATIC")
    lines.append("*BOUNDARY")
    lines.append("NFIX, 1, 3, 0.0")
    if nodal_loads or pretension_loads:
        lines.append("*CLOAD")
        for nid, dof, val in nodal_loads:
            if abs(val) > 1e-15:
                lines.append(f"{int(nid)}, {int(dof)}, {float(val):.8g}")
        for pt_node, pforce in pretension_loads:
            lines.append(f"{pt_node}, 1, {pforce:.8g}")
    lines.append("*NODE FILE")
    lines.append("U")
    lines.append("*EL FILE")
    lines.append("S")
    if contacts:
        lines.append("*CONTACT FILE")
        lines.append("CDIS, CSTR")
    lines.append("*NODE PRINT, NSET=NFIX, TOTALS=ONLY")
    lines.append("RF")
    lines.append("*END STEP")

    if buckle_modes > 0:
        lines.append("*STEP")
        lines.append("*BUCKLE")
        lines.append(f"{int(buckle_modes)}")
        lines.append("*END STEP")

    return "\n".join(lines) + "\n"


def _parse_frd_floats(line: str, count: int) -> list[float]:
    """Разбор фиксированных 12-символьных полей Fortran E12.5 в строках `.frd`."""
    payload = line[13:]
    vals: list[float] = []
    for i in range(count):
        chunk = payload[i * 12:(i + 1) * 12].strip()
        if not chunk:
            break
        vals.append(float(chunk))
    return vals


def parse_ccx_frd(text: str) -> CcxResult:
    """Разобрать ASCII-файл результатов CalculiX `.frd` (перемещения DISP, напряжения STRESS, контакт)."""
    disp_map: dict[int, tuple[float, float, float]] = {}
    stress_map: dict[int, tuple[float, float, float, float, float, float]] = {}
    contact_map: dict[int, float] = {}

    mode = ""
    has_step_headers = False
    cur_step_num = 1
    cur_anal_type = 0  # 0/1 = static, 2 = frequency, 3 = buckling
    seen_disp = False
    seen_stress = False
    contact_comps: list[str] = []
    cpress_idx = 0

    for raw in text.splitlines():
        if raw.startswith("    1PSTEP"):
            has_step_headers = True
            parts = raw.split()
            if len(parts) >= 2:
                try:
                    cur_step_num = int(parts[1])
                except ValueError:
                    pass
            cur_anal_type = 0
            continue
        if raw.startswith("  100CL") or raw.startswith(" 100CL"):
            has_step_headers = True
            # В формате CalculiX `.frd` строка 100CL содержит тип анализа в позициях [56:58] (3=buckling, 2=freq).
            if len(raw) >= 58:
                at_txt = raw[56:58].strip()
                if at_txt.isdigit():
                    cur_anal_type = int(at_txt)
            continue
        if raw.startswith("    1") or raw.startswith(" -4"):
            upper = raw.upper()
            # В многошаговом нелинейном *STATIC (step 1, anal_type 0/1) принимаем все инкременты
            # вплоть до финального (100% нагрузки), но не перезаписываем статику модами *BUCKLE (step>1 или anal_type=2/3).
            is_static_allowed = (
                (cur_step_num <= 1 and cur_anal_type not in (2, 3))
                if has_step_headers else True
            )
            if "DISP" in upper:
                mode = "DISP" if (is_static_allowed and (has_step_headers or not seen_disp)) else ""
            elif "STRESS" in upper:
                mode = "STRESS" if (is_static_allowed and (has_step_headers or not seen_stress)) else ""
            elif "CONTACT" in upper:
                if is_static_allowed:
                    mode = "CONTACT"
                    contact_comps = []
                    cpress_idx = 0
                else:
                    mode = ""
            else:
                mode = ""
            continue
        if raw.startswith(" -5") and mode == "CONTACT":
            tokens = raw[3:].split()
            if tokens:
                comp_name = tokens[0].upper()
                contact_comps.append(comp_name)
                if "CPRESS" in comp_name or "PRESS" in comp_name:
                    cpress_idx = len(contact_comps) - 1
            continue
        if raw.startswith(" -3"):
            if mode == "DISP" and disp_map:
                seen_disp = True
            elif mode == "STRESS" and stress_map:
                seen_stress = True
            mode = ""
            continue
        if not mode or not raw.startswith(" -1"):
            continue
        try:
            nid = int(raw[3:13].strip())
        except ValueError:
            continue
        if mode == "DISP":
            vals = _parse_frd_floats(raw, 3)
            if len(vals) == 3:
                disp_map[nid] = (vals[0], vals[1], vals[2])
        elif mode == "STRESS":
            vals = _parse_frd_floats(raw, 6)
            if len(vals) == 6:
                stress_map[nid] = tuple(vals)  # type: ignore[arg-type]
        elif mode == "CONTACT":
            n_read = max(len(contact_comps), cpress_idx + 1, 4)
            vals = _parse_frd_floats(raw, n_read)
            if len(vals) > cpress_idx:
                contact_map[nid] = vals[cpress_idx]

    if not disp_map:
        raise FemError("в файле .frd CalculiX не найдены перемещения (блок DISP)")

    nids = np.array(sorted(disp_map), dtype=np.int64)
    disp = np.array([disp_map[int(k)] for k in nids], dtype=float)
    stresses = np.array([stress_map.get(int(k), (0.0,) * 6) for k in nids], dtype=float)

    # Мизес по компонентам CalculiX [Sxx, Syy, Szz, Sxy, Syz, Szx].
    sxx, syy, szz = stresses[:, 0], stresses[:, 1], stresses[:, 2]
    sxy, syz, szx = stresses[:, 3], stresses[:, 4], stresses[:, 5]
    vm = np.sqrt(
        0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2)
        + 3.0 * (sxy ** 2 + syz ** 2 + szx ** 2)
    )
    disp_mag = np.linalg.norm(disp, axis=1)
    cpress = np.array([contact_map.get(int(k), 0.0) for k in nids], dtype=float) if contact_map else None

    return CcxResult(
        node_ids=nids,
        displacements=disp,
        stresses=stresses,
        von_mises=vm,
        contact_pressure=cpress,
        max_displacement_mm=float(disp_mag.max()) if len(disp_mag) else 0.0,
        peak_vm_mpa=float(vm.max()) if len(vm) else 0.0,
        vm_p99_mpa=float(np.percentile(vm, 99)) if len(vm) else 0.0,
    )


def parse_ccx_dat(text: str) -> dict[str, Any]:
    """Извлечь коэффициенты потери устойчивости (*BUCKLE) и суммарные реакции опоры из `.dat`."""
    reactions: tuple[float, float, float] | None = None
    m_rf = re.search(
        r"total force \(fx,fy,fz\).*?\n\s*([+-]?\d+\.\d+(?:[eE][+-]?\d+)?)\s+"
        r"([+-]?\d+\.\d+(?:[eE][+-]?\d+)?)\s+([+-]?\d+\.\d+(?:[eE][+-]?\d+)?)",
        text, re.I | re.S,
    )
    if m_rf:
        reactions = (float(m_rf.group(1)), float(m_rf.group(2)), float(m_rf.group(3)))

    buckling: list[float] = []
    in_buckle = False
    for line in text.splitlines():
        if "B U C K L I N G   F A C T O R" in line.upper():
            in_buckle = True
            continue
        if in_buckle:
            m = re.match(r"^\s*\d+\s+([+-]?\d+\.\d+(?:[eE][+-]?\d+)?)", line)
            if m:
                buckling.append(float(m.group(1)))
            elif line.strip() and "MODE" not in line.upper():
                in_buckle = False

    return {"reactions_n": reactions, "buckling_factors": tuple(buckling)}


def run_ccx(
    inp_text: str,
    *,
    cache_root: Path,
    timeout_s: float = 120.0,
    ccx_bin: str | None = None,
) -> CcxResult:
    """Запустить внешний `ccx` во временной папке `<project>/.datum/ccx/<hash>/` с очисткой дочерних процессов."""
    binary = ccx_bin or ccx_available()
    if not binary:
        raise FemError(
            "CalculiX (`ccx`) не найден в системе. Установите его (macOS: `brew install calculix-ccx`, "
            "Linux: `sudo apt install calculix-ccx`) или укажите путь в переменной `DATUM_CCX`. "
            "Без `ccx` доступны встроенные решатели Уровней 1–3А (`frame_solve`, `fem_solve`)."
        )
    digest = hashlib.sha256(inp_text.encode("utf-8")).hexdigest()[:16]
    work = Path(cache_root) / digest
    work.mkdir(parents=True, exist_ok=True)
    job = "datum_job"
    (work / f"{job}.inp").write_text(inp_text, encoding="utf-8")

    t0 = time.perf_counter()
    env = {**os.environ, "OMP_NUM_THREADS": str(min(4, os.cpu_count() or 1))}
    proc = subprocess.Popen(
        [binary, "-i", job],
        cwd=work,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        proc.communicate()
        raise FemError(f"CalculiX превысил таймаут {timeout_s:g} с") from exc
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            proc.wait()

    frd_path = work / f"{job}.frd"
    dat_path = work / f"{job}.dat"
    if proc.returncode != 0 or not frd_path.is_file():
        tail = (stderr or stdout or "").strip().splitlines()[-8:]
        raise FemError(f"CalculiX завершился с кодом {proc.returncode}: " + " | ".join(tail))

    res = parse_ccx_frd(frd_path.read_text(encoding="utf-8", errors="replace"))
    dat_info = parse_ccx_dat(dat_path.read_text(encoding="utf-8", errors="replace")) if dat_path.is_file() else {}
    ms = (time.perf_counter() - t0) * 1000
    return CcxResult(
        node_ids=res.node_ids,
        displacements=res.displacements,
        stresses=res.stresses,
        von_mises=res.von_mises,
        contact_pressure=res.contact_pressure,
        max_displacement_mm=res.max_displacement_mm,
        peak_vm_mpa=res.peak_vm_mpa,
        vm_p99_mpa=res.vm_p99_mpa,
        buckling_factors=dat_info.get("buckling_factors", ()),
        reactions_n=dat_info.get("reactions_n"),
        work_dir=str(work),
        ms=ms,
    )
