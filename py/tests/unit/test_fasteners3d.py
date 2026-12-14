"""Тесты процедурного 3D-генератора крепежа, свёрл, клея и многоузлового GLB инструкции."""

from __future__ import annotations

import json
import struct
from pathlib import Path

from datum.doc.project import Project
from datum.fab.sku import assign_skus
from datum.geom import box
from datum.viz.fasteners3d import (
    bolt_and_nut_meshes,
    build_guide_glb,
    dowel_mesh,
    drill_ghost_mesh,
    glue_meshes,
    screw_mesh,
)


def _read_glb_json(glb: bytes) -> dict:
    assert glb[:4] == b"glTF"
    json_len, chunk_type = struct.unpack("<II", glb[12:20])
    assert chunk_type == 0x4E4F534A
    return json.loads(glb[20:20 + json_len].decode("utf-8"))


def test_procedural_fastener_and_glue_meshes_are_lightweight_and_valid():
    sv, sf = screw_mesh(d_outer_mm=4.0, length_mm=40.0, head="countersunk", head_d_mm=8.0)
    assert 60 <= len(sf) <= 450 and sv.shape[1] == 3

    (bv, bf), (nv, nf) = bolt_and_nut_meshes(d_outer_mm=6.0, length_mm=50.0)
    assert len(bf) > 20 and len(nf) > 20

    dv, df = dowel_mesh(d_outer_mm=8.0, length_mm=35.0)
    assert len(df) > 20

    gv, gf = drill_ghost_mesh(pilot_d_mm=2.5, depth_mm=30.0)
    assert len(gf) > 20

    a = box(0, 120, 0, 60, 0, 20)
    b = box(0, 120, 0, 60, 20, 38)
    for pat in ("zig_zag", "perimeter", "dots"):
        (pv, pf), (bv2, bf2), meta = glue_meshes(b, a, pattern=pat)
        assert len(pf) == 2 and len(bf2) > 10 and meta["area_mm2"] > 7000.0


def test_build_guide_glb_packs_parts_fasteners_drills_and_glue(tmp_path: Path):
    for sub in ("parts", "params"):
        (tmp_path / sub).mkdir(parents=True)
    (tmp_path / "datum.toml").write_text('schema = 1\nname = "Полка"\n[workshop]\ndomain = "workshop"\n', encoding="utf-8")
    (tmp_path / "params" / "base.yaml").write_text(
        "L: {value: 200, unit: mm, provenance: chosen, reason: 'длина'}\n", encoding="utf-8"
    )
    (tmp_path / "parts" / "p.py").write_text(
        "from datum.build import P, Stock, part\n"
        "from datum.geom import box\n\n"
        "@part('Опора', stock=Stock('wood', 'Сосна', 'Брусок', {'длина': 'L', 'ширина': 40, 'толщина': 40}))\n"
        "def base(): return box(0, P.L, 0, 40, 0, 40)\n"
        "@part('Полка', stock=Stock('wood', 'Берёзовая фанера', 'Лист', {'длина': 'L', 'ширина': 40, 'толщина': 18}))\n"
        "def top(): return box(0, P.L, 0, 40, 40, 58)\n",
        encoding="utf-8",
    )
    (tmp_path / "assembly.yaml").write_text(
        "order: [Опора, Полка]\n"
        "parts:\n"
        "  Полка:\n"
        "    insert: '-Z'\n"
        "    connections:\n"
        "      - id: s1\n"
        "        kind: screw\n"
        "        against: Опора\n"
        "        axis: '-Z'\n"
        "        positions: [[40, 20, 58], [160, 20, 58]]\n"
        "        spec: {label: 'Шуруп 4 × 40 мм', d_outer_mm: 4, length_mm: 40, pilot_d_mm: 2.5}\n"
        "      - id: g1\n"
        "        kind: glue\n"
        "        against: Опора\n"
        "        spec: {adhesive: PVA_D3, pattern: zig_zag}\n",
        encoding="utf-8",
    )

    pr = Project.open(tmp_path)
    built = pr.build()
    skus = assign_skus(pr, built)
    glb, meta = build_guide_glb(pr, built, skus)
    gltf = _read_glb_json(glb)

    names = {n["name"] for n in gltf["nodes"]}
    assert "part::Опора" in names and "part::Полка" in names
    assert "fastener::s2::s1::0" in names and "fastener::s2::s1::1" in names
    assert "drill::s2::s1::0" in names and "drill::s2::s1::1" in names
    assert "glue_pad::s2::g1" in names and "glue_bead::s2::g1" in names
    # Проверяем, что node_id сохранён в extras каждого узла (защита от санитизации GLTFLoader).
    node_ids = {n.get("extras", {}).get("node_id") for n in gltf["nodes"] if "mesh" in n}
    assert "fastener::s2::s1::0" in node_ids and "part::Полка" in node_ids
    assert len(meta["connections"]) == 2
    assert len(glb) < 250_000
