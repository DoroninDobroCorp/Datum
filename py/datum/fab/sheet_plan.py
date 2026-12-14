"""2D-раскрой листовых материалов (фанера, МДФ, ЛДСП, листовая сталь) с гильотинными резами.

Использует открытую библиотеку `rectpack` (Apache-2.0) с алгоритмом `GuillotineBssfSas`
(сквозные прямые резы циркулярной/погружной пилой от края до края), учитывая
ширину пропила `kerf_mm`, припуск на торцовку кромок `trim_mm` и направление
текстуры шпона `grain_axis: "length" | "none"`.
"""

from __future__ import annotations

from collections import defaultdict
from math import isfinite

import yaml
from rectpack import GuillotineBssfSas, PackingMode, newPacker

from datum.fab.stock import ON_SITE_RESERVE_MM

__all__ = ["plan_sheets"]


def _mm(value, field: str, minimum: float = 0.0) -> float:
    if type(value) not in (int, float) or not isfinite(value) or value < minimum:
        raise ValueError(f"stock.yaml: {field} — число в мм, минимум {minimum:g}")
    return float(value)


def _is_sheet_row(row: dict, sheet_keys: set[str]) -> bool:
    if row["source"] and row["source"] in sheet_keys:
        return True
    if row["source"]:
        return False
    prof = str(row.get("profile", "")).strip().lower()
    dims = row.get("dimensions_mm") or {}
    return ("лист" in prof or "фанер" in row.get("material", "").lower() or "мдф" in row.get("material", "").lower()
            or "лдсп" in row.get("material", "").lower()) and {"длина", "ширина", "толщина"} <= dims.keys()


def plan_sheets(project, rows: list[dict]) -> dict | None:
    """Разложить листовые детали по подтверждённым листам из `data/stock.yaml` (`sheets:`)."""
    path = project.root / "data" / "stock.yaml"
    if not path.is_file():
        return None
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError("stock.yaml: ожидался словарь")
    sheets_cfg = raw.get("sheets")
    if not sheets_cfg:
        return None
    if not isinstance(sheets_cfg, dict):
        raise ValueError("stock.yaml: sheets — словарь «ключ_листа: [список листов]»")

    kerf = _mm(raw.get("kerf_mm", 3), "kerf_mm")
    trim = _mm(raw.get("trim_mm", 0), "trim_mm")
    sheet_keys = set(sheets_cfg)

    # Разбираем доступные подтверждённые листы по ключам.
    inventory_by_key: dict[str, list[dict]] = {}
    for key, items in sheets_cfg.items():
        if not isinstance(items, list):
            raise ValueError(f"stock.yaml: sheets.{key} — список листов")
        seen_ids: set[str] = set()
        parsed = []
        for item in items:
            if not isinstance(item, dict) or set(item) - {
                "id", "length_mm", "width_mm", "thickness_mm", "grain_axis", "status", "note",
            }:
                raise ValueError(f"stock.yaml: sheets.{key} — лист с id, размерами, grain_axis и status")
            sid = item.get("id")
            if not isinstance(sid, str) or not sid.strip() or sid in seen_ids:
                raise ValueError(f"stock.yaml: sheets.{key} — у каждого листа уникальный id")
            seen_ids.add(sid)
            status = item.get("status")
            if status not in ("confirmed", "estimate", "historical", "reserved"):
                raise ValueError(f"stock.yaml: лист {sid}: неизвестный status {status!r}")
            grain_axis = str(item.get("grain_axis", "length")).strip().lower()
            if grain_axis not in ("length", "none"):
                raise ValueError(f"stock.yaml: лист {sid}: grain_axis — 'length' или 'none'")
            if status == "confirmed":
                parsed.append({
                    "source": key,
                    "id": sid,
                    "length_mm": _mm(item.get("length_mm"), f"{sid}.length_mm", 1.0),
                    "width_mm": _mm(item.get("width_mm"), f"{sid}.width_mm", 1.0),
                    "thickness_mm": _mm(item.get("thickness_mm"), f"{sid}.thickness_mm", 1.0),
                    "grain_axis": grain_axis,
                })
        inventory_by_key[key] = parsed

    # Распределяем листовые детали по ключам `sheets`.
    reqs_by_key: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        if not _is_sheet_row(row, sheet_keys):
            continue
        dims = row["dimensions_mm"]
        if not {"длина", "ширина", "толщина"} <= dims.keys():
            continue
        src = row["source"]
        if not src:
            # Подбираем ключ листа по совпадению толщины.
            t_req = float(dims["толщина"])
            matching = [
                k for k, inv in inventory_by_key.items()
                if any(abs(sh["thickness_mm"] - t_req) <= 0.5 for sh in inv)
            ]
            if not matching:
                continue
            src = matching[0]
        on_site = bool(row["on_site"])
        for pname in row["names"]:
            reqs_by_key[src].append({
                "name": pname,
                "length_mm": float(dims["длина"]) + (ON_SITE_RESERVE_MM if on_site else 0.0),
                "width_mm": float(dims["ширина"]),
                "thickness_mm": float(dims["толщина"]),
                "on_site": on_site,
            })

    if not reqs_by_key:
        return None

    # Упаковываем каждую группу листов гильотинным алгоритмом rectpack (масштаб ×10 для точных 0.1 мм).
    SCALE = 10
    kerf_i = int(round(kerf * SCALE))
    used_sheets: list[dict] = []
    missing: list[dict] = []

    for src, parts in sorted(reqs_by_key.items()):
        inv = inventory_by_key.get(src, [])
        if not inv:
            for p in parts:
                missing.append({"source": src, **p})
            continue

        # Отделяем детали, чья толщина не совпадает ни с одним листом источника `src` (допуск 0.5 мм).
        matched_parts: list[dict] = []
        for p in parts:
            if any(abs(sh["thickness_mm"] - p["thickness_mm"]) <= 0.5 for sh in inv):
                matched_parts.append(p)
            else:
                avail_t = sorted({sh["thickness_mm"] for sh in inv})
                missing.append({
                    "source": src, **p,
                    "reason": f"толщина детали {p['thickness_mm']:g} мм не совпадает с листами {src} ({avail_t} мм)",
                })
        if not matched_parts:
            continue
        parts = matched_parts

        # Разрешаем поворот на 90° только если у листа нет направленной текстуры шпона (`grain_axis == "none"`).
        allow_rot = all(sh["grain_axis"] == "none" for sh in inv)
        packer = newPacker(mode=PackingMode.Offline, pack_algo=GuillotineBssfSas, rotation=allow_rot)

        # Сортируем листы от меньшего к большему, чтобы сначала тратить обрезки.
        sorted_inv = sorted(inv, key=lambda s: (s["length_mm"] * s["width_mm"], s["id"]))
        for idx_s, sh in enumerate(sorted_inv):
            eff_l = max(0.0, sh["length_mm"] - 2.0 * trim)
            eff_w = max(0.0, sh["width_mm"] - 2.0 * trim)
            # Добавляем kerf к границам листа, чтобы последняя деталь у кромки не требовала лишнего пропила.
            packer.add_bin(int(round((eff_l + kerf) * SCALE)), int(round((eff_w + kerf) * SCALE)), bid=idx_s)

        part_by_rid: dict[int, dict] = {}
        for rid, p in enumerate(parts):
            part_by_rid[rid] = p
            w_i = int(round(p["length_mm"] * SCALE)) + kerf_i
            h_i = int(round(p["width_mm"] * SCALE)) + kerf_i
            packer.add_rect(w_i, h_i, rid=rid)

        packer.pack()

        placed_rids: set[int] = set()
        cuts_by_bin: dict[int, list[dict]] = defaultdict(list)
        for abin in packer:
            bid = int(abin.bid)
            for rect in abin:
                rid = int(rect.rid)
                placed_rids.add(rid)
                p = part_by_rid[rid]
                rw = (rect.width - kerf_i) / SCALE
                rh = (rect.height - kerf_i) / SCALE
                rotated = abs(rw - p["width_mm"]) < abs(rw - p["length_mm"]) and abs(p["length_mm"] - p["width_mm"]) > 0.5
                cuts_by_bin[bid].append({
                    "name": p["name"],
                    "x_mm": round(trim + rect.x / SCALE, 2),
                    "y_mm": round(trim + rect.y / SCALE, 2),
                    "length_mm": round(rw, 2),
                    "width_mm": round(rh, 2),
                    "rotated": rotated,
                    "on_site": p["on_site"],
                })

        for rid, p in part_by_rid.items():
            if rid not in placed_rids:
                missing.append({"source": src, **p})

        for bid, cuts in sorted(cuts_by_bin.items()):
            sh = sorted_inv[bid]
            total_area = sh["length_mm"] * sh["width_mm"]
            used_area = sum(c["length_mm"] * c["width_mm"] for c in cuts)
            max_x = max(c["x_mm"] + c["length_mm"] for c in cuts)
            max_y = max(c["y_mm"] + c["width_mm"] for c in cuts)
            offcuts = []
            rem_x = sh["length_mm"] - trim - max_x - kerf
            rem_y = sh["width_mm"] - trim - max_y - kerf
            if rem_x >= 40.0:
                offcuts.append({"length_mm": round(rem_x, 1), "width_mm": round(sh["width_mm"] - 2 * trim, 1)})
            if rem_y >= 40.0:
                offcuts.append({"length_mm": round(max_x - trim, 1), "width_mm": round(rem_y, 1)})
            used_sheets.append({
                **sh,
                "cuts": cuts,
                "utilization_pct": round(100.0 * used_area / max(total_area, 1.0), 1),
                "offcuts": offcuts,
            })

    return {"kerf_mm": kerf, "trim_mm": trim, "sheets": used_sheets, "missing": missing}
