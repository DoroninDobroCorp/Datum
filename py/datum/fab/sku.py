"""Каноническая группировка деталей по типоразмерам (SKU) и сквозная цветовая палитра.

Правило: одинаковые по размерам, материалу и форме детали (например «Левая опора» и
«Правая опора», построенные в разных координатах сборки) всегда получают ОДИН код (`A`)
и ОДИН цвет; детали разных типоразмеров получают гарантированно РАЗНЫЕ цвета.
"""

from __future__ import annotations

from dataclasses import dataclass

from datum.geom import area, man, to_trimesh, vol

__all__ = ["SKU_PALETTE", "SkuGroup", "SkuMap", "assign_skus", "invariant_shape_signature"]

#: 14 высококонтрастных, дружественных к цветослабости мастерских оттенков.
SKU_PALETTE: tuple[str, ...] = (
    "#4E79A7",  # A: тёплый синий сланцевый
    "#E18732",  # B: терракотово-янтарный
    "#59A14F",  # C: шалфейно-изумрудный
    "#D45B63",  # D: бруснично-коралловый
    "#499894",  # E: бирюзовый
    "#D7B546",  # F: горчично-охристый
    "#8C6BB1",  # G: сливово-индиго
    "#9D7660",  # H: медно-коричневый
    "#3B9AB2",  # I: лазурно-стальной
    "#C25975",  # J: ягодный
    "#6B8E23",  # K: оливковый
    "#E67E5A",  # L: кораллово-медный
    "#5B7C99",  # M: серо-синий
    "#B07AA1",  # N: сиреневый
)


def _code_for_index(idx: int) -> str:
    """0 → 'A', 25 → 'Z', 26 → 'AA', …"""
    chars: list[str] = []
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


@dataclass(frozen=True)
class SkuGroup:
    """Одна группа одинаковых по типоразмеру и форме деталей."""

    code: str
    color: str
    parts: tuple[str, ...]
    material: str
    profile: str
    dimensions_mm: dict[str, float]
    label: str

    @property
    def count(self) -> int:
        return len(self.parts)


@dataclass(frozen=True)
class SkuMap:
    """Сквозная карта типоразмеров и цветов проекта."""

    groups: tuple[SkuGroup, ...]
    by_part: dict[str, SkuGroup]

    def color_of(self, part_name: str, default: str = "#9099a2") -> str:
        g = self.by_part.get(part_name)
        return g.color if g is not None else default

    def code_of(self, part_name: str) -> str:
        g = self.by_part.get(part_name)
        return g.code if g is not None else ""

    def as_dict(self) -> dict:
        return {
            "groups": [
                {
                    "code": g.code,
                    "color": g.color,
                    "parts": list(g.parts),
                    "count": g.count,
                    "material": g.material,
                    "profile": g.profile,
                    "dimensions_mm": g.dimensions_mm,
                    "label": g.label,
                }
                for g in self.groups
            ],
            "by_part": {name: {"code": g.code, "color": g.color} for name, g in self.by_part.items()},
        }


def invariant_shape_signature(solid) -> tuple[float, float, tuple[float, float, float]]:
    """Инвариантный к переносу и повороту отпечаток формы: (объём, площадь, OBB-габариты)."""
    v = round(float(vol(solid)), 1)
    a = round(float(area(solid)), 1)
    mesh = to_trimesh(man(solid))
    obb = tuple(round(float(x), 1) for x in sorted(mesh.bounding_box_oriented.extents, reverse=True))
    return (v, a, obb)


def assign_skus(project, built: dict) -> SkuMap:
    """Сгруппировать детали проекта по каноническому типоразмеру и назначить коды `A, B, C…` и цвета."""
    values = project.params.resolve()
    # Порядок присвоения кодов — по первому появлению в `assembly.order`, затем прочие по алфавиту.
    ordered_names: list[str] = []
    for name in project.assembly.order:
        if name in built and built[name].ok and name not in ordered_names:
            ordered_names.append(name)
    for name in sorted(built):
        if built[name].ok and name not in ordered_names:
            ordered_names.append(name)

    buckets: dict[tuple, list[str]] = {}
    meta: dict[tuple, tuple[str, str, dict[str, float]]] = {}
    key_order: list[tuple] = []

    for name in ordered_names:
        solid = built[name].solid
        pdef = project.parts[name]
        sig = invariant_shape_signature(solid)
        if pdef.stock is not None:
            sizes = pdef.stock.sizes(project.params, values)
            canon_dims = tuple(sorted(round(v, 1) for v in sizes.values()))
            key = (
                pdef.stock.kind,
                pdef.stock.material.strip().lower(),
                pdef.stock.profile.strip().lower(),
                canon_dims,
                sig,
            )
            mat_label = pdef.stock.material
            prof_label = pdef.stock.profile
        else:
            sizes = {"L": sig[2][0], "W": sig[2][1], "T": sig[2][2]}
            key = ("part", sig)
            mat_label = ""
            prof_label = ""

        if key not in buckets:
            buckets[key] = []
            meta[key] = (mat_label, prof_label, sizes)
            key_order.append(key)
        buckets[key].append(name)

    groups: list[SkuGroup] = []
    by_part: dict[str, SkuGroup] = {}
    for idx, key in enumerate(key_order):
        code = _code_for_index(idx)
        color = SKU_PALETTE[idx % len(SKU_PALETTE)]
        parts = tuple(buckets[key])
        mat_label, prof_label, sizes = meta[key]
        dim_txt = " × ".join(f"{v:g}" for v in sizes.values())
        label_parts = [x for x in (mat_label, prof_label, f"{dim_txt} мм" if dim_txt else "") if x]
        group = SkuGroup(
            code=code,
            color=color,
            parts=parts,
            material=mat_label,
            profile=prof_label,
            dimensions_mm=sizes,
            label=" · ".join(label_parts) if label_parts else parts[0],
        )
        groups.append(group)
        for p in parts:
            by_part[p] = group

    return SkuMap(groups=tuple(groups), by_part=by_part)
