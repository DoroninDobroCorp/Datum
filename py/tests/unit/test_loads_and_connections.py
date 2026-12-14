"""Фаза 1: породный каталог материалов, loads.yaml, connections и load_presets."""

from __future__ import annotations

from pathlib import Path

import pytest

from datum.doc.assembly import Assembly, AssemblyError
from datum.doc.connections import (
    ConnectionError,
    connection_referenced_params,
    resolve_connection,
)
from datum.doc.loads import Loads, LoadsError, direction_vector
from datum.doc.materials import (
    WORKSHOP_CATALOG,
    describe_workshop,
    k_mod_for_duration,
    resolve_workshop_material,
    workshop_material_params,
)
from datum.doc.project import Project, ProjectError
from datum.fab.stock import Stock
from datum.std.load_presets import LOAD_PRESETS, preset_params, suggest_preset


def test_stock_grain_dir_defaults_and_validation():
    s = Stock("wood", "Сосна", "Брусок", {"длина": 200, "ширина": 40, "толщина": 20})
    assert s.grain_dir == "auto"
    s2 = Stock("wood", "Орегонская сосна", "Брусок", {"длина": 200}, grain_dir="+x")
    assert s2.grain_dir == "+X"
    s3 = Stock("metal", "Сталь", "Уголок", {"длина": 200}, grain_dir="NONE")
    assert s3.grain_dir == "none"
    with pytest.raises(ValueError, match="grain_dir"):
        Stock("wood", "Сосна", "Брусок", {"длина": 200}, grain_dir="diagonal")


def test_workshop_catalog_distinguishes_common_pine_and_oregon_pine():
    pine = resolve_workshop_material("Сосна обыкновенная")
    pine2 = resolve_workshop_material("Сосна")
    oregon = resolve_workshop_material("Орегонская сосна")
    oregon2 = resolve_workshop_material("Oregon Pine")
    oregon3 = resolve_workshop_material("Дугласия")
    assert pine is not None and pine == pine2 and pine.code == "PINE_COMMON"
    assert oregon is not None and oregon == oregon2 == oregon3 and oregon.code == "OREGON_PINE"

    # Физическая достоверность пород: орегон существенно жёстче, прочнее и плотнее, но сильнее колется.
    assert oregon.E_L > pine.E_L * 1.4
    assert oregon.f_m > pine.f_m * 1.4
    assert oregon.density > pine.density * 1.15
    assert pine.splitting_class == "low_split"
    assert oregon.splitting_class == "high_split"
    assert resolve_workshop_material("Дуб").splitting_class == "must_predrill"
    assert resolve_workshop_material("Березовая фанера").code == "BIRCH_PLYWOOD"
    assert resolve_workshop_material("Сталь").isotropic is True
    assert "Орегонская сосна" in describe_workshop("Oregon Pine")

    assert k_mod_for_duration(pine, "long_term") == pytest.approx(0.70)
    assert k_mod_for_duration(pine, "short_term") == pytest.approx(0.90)
    assert k_mod_for_duration(WORKSHOP_CATALOG["STEEL_S235"], "long_term") == pytest.approx(1.0)


def test_workshop_material_params_have_provenance_and_ranges():
    p_pine = workshop_material_params("Сосна")
    p_oregon = workshop_material_params("Орегонская сосна")
    assert p_pine["MAT_PINE_COMMON_E_L"]["value"] == 9000.0
    assert p_pine["MAT_PINE_COMMON_E_L"]["provenance"] == "assumed"
    assert len(p_pine["MAT_PINE_COMMON_E_L"]["range"]) == 2
    assert p_oregon["MAT_OREGON_PINE_E_L"]["value"] == 13500.0
    assert p_oregon["MAT_OREGON_PINE_F_M"]["provenance"] == "standard"
    assert "MAT_BIRCH_PLYWOOD_F_VR" in workshop_material_params("Берёзовая фанера")


def test_assembly_connections_parse_resolve_and_hardware_totals():
    raw = {
        "order": ["Левая опора", "Правая опора", "Полка"],
        "parts": {
            "Полка": {
                "insert": "-Z",
                "hardware": {"Шуруп 4 × 40 мм": 2},
                "connections": [
                    {
                        "id": "полка_левая",
                        "kind": "screw",
                        "against": "Левая опора",
                        "axis": "-Z",
                        "positions": [[19.0, 45.0, 88.0], [19.0, 135.0, 88.0]],
                        "spec": {
                            "label": "Шуруп 4 × 40 мм",
                            "d_outer_mm": 4.0,
                            "d_root_mm": 2.6,
                            "length_mm": 40.0,
                            "thread_length_mm": 28.0,
                            "head": "countersunk",
                            "head_d_mm": 8.0,
                            "pilot_d_mm": 2.5,
                            "clearance_d_mm": 4.5,
                            "yield_moment_nmm": "${params.MY_4MM}",
                        },
                    },
                    {
                        "id": "полка_правая",
                        "kind": "screw",
                        "against": "Правая опора",
                        "axis": "-Z",
                        "positions": [[341.0, 45.0, 88.0], [341.0, 135.0, 88.0]],
                        "spec": {
                            "label": "Шуруп 4 × 40 мм",
                            "d_outer_mm": 4.0,
                            "length_mm": 40.0,
                        },
                    },
                    {
                        "id": "клей_левая",
                        "kind": "glue",
                        "against": "Левая опора",
                        "spec": {
                            "adhesive": "PVA_D3",
                            "pattern": "zig_zag",
                            "shear_strength_mpa": "${params.PVA_SHEAR}",
                        },
                    },
                ],
            }
        },
    }
    asm = Assembly.from_dict(raw)
    conns = asm.all_connections()
    assert len(conns) == 3
    # На шаге «Полка» 4 шурупа из connections против 2 в hardware → берётся максимум 4, без удвоения.
    assert asm.hardware_totals() == {"Шуруп 4 × 40 мм": 4}
    assert connection_referenced_params(conns) == {"MY_4MM", "PVA_SHEAR"}

    resolved = resolve_connection(conns[0], {"MY_4MM": 4500.0})
    assert resolved.fastener.yield_moment_nmm == pytest.approx(4500.0)
    assert resolved.positions == ((19.0, 45.0, 88.0), (19.0, 135.0, 88.0))


def test_assembly_connections_validation_errors():
    with pytest.raises(AssemblyError, match="отсутствует в order"):
        Assembly.from_dict({
            "order": ["А", "Б"],
            "parts": {
                "Б": {
                    "connections": [{
                        "id": "c1", "kind": "screw", "against": "НетТакой",
                        "axis": "-Z", "positions": [[0, 0, 10]],
                        "spec": {"d_outer_mm": 4, "length_mm": 30},
                    }]
                }
            },
        })
    with pytest.raises(AssemblyError, match="непонятные ключи"):
        Assembly.from_dict({
            "order": ["А", "Б"],
            "parts": {
                "Б": {
                    "connections": [{
                        "id": "c1", "kind": "glue", "against": "А",
                        "spec": {"adhesive": "PVA_D3", "patern": "dots"},
                    }]
                }
            },
        })


def test_loads_yaml_parse_resolve_and_validation():
    raw = {
        "use_class": "light_domestic",
        "service_duration": "long_term",
        "target_safety_factor": 1.5,
        "safety_factor_band": [1.35, 1.85],
        "max_deflection_ratio": 250,
        "cases": [
            {
                "id": "рабочая_полка",
                "title": "Равномерная загрузка",
                "kind": "service",
                "required_safety": 1.5,
                "loads": [{
                    "target": "@Полка",
                    "face": "z_max",
                    "distribution": "uniform",
                    "force_n": "${expr: PAYLOAD_KG * 9.81}",
                    "direction": "-Z",
                }],
            },
            {
                "id": "опирание_рукой",
                "title": "Опирание сбоку",
                "kind": "accidental",
                "required_safety": 1.25,
                "loads": [{
                    "target": "@Полка",
                    "region": [0, 0, 70, 360, 35, 90],
                    "distribution": "patch",
                    "force_n": "${params.HAND_LEAN_N}",
                    "direction": [0.25, 0.0, -1.0],
                }],
            },
        ],
        "supports": [{
            "targets": ["@Левая опора", "@Правая опора"],
            "face": "z_min",
            "condition": "resting_friction",
            "friction": "${params.TABLE_MU}",
        }],
        "sizing_lock": {"Левая опора": "пилим из остатка A1"},
    }
    loads = Loads.from_dict(raw)
    assert loads.target_safety_factor == 1.5
    assert loads.safety_factor_band == (1.35, 1.85)
    assert loads.referenced_params() == {"PAYLOAD_KG", "HAND_LEAN_N", "TABLE_MU"}
    loads.validate_parts({"Левая опора", "Правая опора", "Полка"})

    resolved = loads.resolve({"PAYLOAD_KG": 8.0, "HAND_LEAN_N": 120.0, "TABLE_MU": 0.35})
    assert resolved.cases[0].loads[0].force_n == pytest.approx(78.48)
    assert resolved.cases[1].loads[0].force_n == pytest.approx(120.0)
    assert resolved.supports[0].friction == pytest.approx(0.35)

    dv = direction_vector([0.25, 0.0, -1.0])
    assert abs(dv[0] ** 2 + dv[1] ** 2 + dv[2] ** 2 - 1.0) < 1e-12

    with pytest.raises(LoadsError, match="непонятные ключи"):
        Loads.from_dict({"use_clas": "light_domestic"})
    with pytest.raises(LoadsError, match="нет детали"):
        loads.validate_parts({"Левая опора", "Полка"})


def test_project_open_workshop_materials_and_loads(tmp_path: Path):
    root = tmp_path / "bench"
    for sub in ("parts", "params", "checks"):
        (root / sub).mkdir(parents=True)
    (root / "datum.toml").write_text(
        'schema = 1\nname = "Скамья"\n[workshop]\ndomain = "workshop"\n',
        encoding="utf-8",
    )
    (root / "params" / "base.yaml").write_text(
        "L: {value: 400, unit: mm, provenance: chosen, reason: 'ширина'}\n"
        "PAYLOAD_KG: {value: 10, unit: '', provenance: assumed, range: [5, 15], reason: 'груз'}\n"
        "TABLE_MU: {value: 0.35, unit: '', provenance: assumed, range: [0.25, 0.5], reason: 'трение'}\n",
        encoding="utf-8",
    )
    (root / "parts" / "bench.py").write_text(
        "from datum.build import P, Stock, part\n"
        "from datum.geom import box\n\n"
        "@part('Опора', stock=Stock('wood', 'Орегонская сосна', 'Брусок', {'длина': 'L'}))\n"
        "def leg():\n"
        "    return box(0, P.L, 0, 40, 0, 40)\n\n"
        "@part('Сиденье', stock=Stock('wood', 'Сосна обыкновенная', 'Доска', {'длина': 'L'}))\n"
        "def seat():\n"
        "    return box(0, P.L, 0, 200, 40, 60)\n",
        encoding="utf-8",
    )
    (root / "loads.yaml").write_text(
        "use_class: general_furniture\n"
        "cases:\n"
        "  - id: service\n"
        "    title: Нагрузка\n"
        "    loads:\n"
        "      - target: '@Сиденье'\n"
        "        face: z_max\n"
        "        force_n: '${expr: PAYLOAD_KG * 9.81}'\n"
        "        direction: '-Z'\n"
        "supports:\n"
        "  - targets: ['@Опора']\n"
        "    face: z_min\n"
        "    condition: resting_friction\n"
        "    friction: '${params.TABLE_MU}'\n",
        encoding="utf-8",
    )

    pr = Project.open(root)
    assert pr.domain == "workshop"
    # Не подмешивает PLA, но подгружает обе использованные породы!
    assert "MAT_E" not in pr.params
    assert pr.params["MAT_OREGON_PINE_E_L"].value == pytest.approx(13500.0)
    assert pr.params["MAT_PINE_COMMON_E_L"].value == pytest.approx(9000.0)
    assert pr.loads is not None
    run = pr.run_checks()
    assert pr.unread_params(run) == []


def test_load_presets_and_suggestion():
    assert set(LOAD_PRESETS) >= {
        "desktop_shelf", "bookshelf", "desk", "workbench", "stool_chair", "wall_bracket"
    }
    assert suggest_preset("Сделай книжную полку 800 мм").key == "bookshelf"
    assert suggest_preset("Нужен табурет из орегона").key == "stool_chair"
    assert suggest_preset("Настольная полочка для мелочей").key == "desktop_shelf"
    params = preset_params("bookshelf", span_mm=800.0)
    assert params["LOAD_SERVICE_N"]["value"] == pytest.approx(400.0)
    assert params["LOAD_SERVICE_N"]["provenance"] == "assumed"
