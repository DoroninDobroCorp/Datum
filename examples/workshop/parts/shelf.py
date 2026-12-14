"""Деревянное основание и стальной бортик для мелочей."""

from datum.build import P, Stock, part
from datum.geom import box, cyl_z, diff, prism_yz

FOOT = Stock(
    "wood", "Сосна", "Строганый брусок",
    {"длина": "FOOT_D", "ширина": "FOOT_W", "толщина": "FOOT_H"},
    "Торцевать под 90°, зачистить торцы", source="38x70", grain_dir="+Y",
)


@part("Левая опора", stock=FOOT, color="#b78954")
def left_foot():
    return box(0, P.FOOT_W, 0, P.FOOT_D, 0, P.FOOT_H)


@part("Правая опора", stock=FOOT, color="#b78954")
def right_foot():
    return box(P.DECK_L - P.FOOT_W, P.DECK_L, 0, P.FOOT_D, 0, P.FOOT_H)


@part("Полка", color="#d3a269", stock=Stock(
    "wood", "Берёзовая фанера", "Лист",
    {"длина": "DECK_L", "ширина": "DECK_D", "толщина": "DECK_T"},
    "Просверлить четыре проходных отверстия и зенковать сверху",
    source="plywood_18", grain_dir="+X",
))
def deck():
    z = P.FOOT_H
    holes = [
        cyl_z(P.WOOD_HOLE, z - 1, z + P.DECK_T + 1, x=x, y=y, n=24)
        for x in (P.FOOT_W / 2, P.DECK_L - P.FOOT_W / 2)
        for y in (P.DECK_D / 4, 3 * P.DECK_D / 4)
    ]
    return diff(box(0, P.DECK_L, 0, P.DECK_D, z, z + P.DECK_T), holes)


@part("Задний бортик", color="#3786a1", stock=Stock(
    "metal", "Сталь", "Равнополочный уголок",
    {"длина": "RAIL_L", "полка": "RAIL_LEG", "толщина": "RAIL_T"},
    "Отрезать, снять заусенцы и просверлить три отверстия в нижней полке уголка",
    grain_dir="none",
))
def back_rail():
    y = P.DECK_D
    z = P.FOOT_H + P.DECK_T
    leg, t = P.RAIL_LEG, P.RAIL_T
    profile = [(y - leg, z), (y, z), (y, z + leg),
               (y - t, z + leg), (y - t, z + t), (y - leg, z + t)]
    rail = prism_yz(profile, 0, P.RAIL_L)
    return diff(rail, [
        cyl_z(P.METAL_HOLE, z - 1, z + t + 1, x=P.RAIL_L * fraction,
              y=y - leg / 2, n=24)
        for fraction in (0.125, 0.5, 0.875)
    ])
