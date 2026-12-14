"""Сборочная инструкция по геометрии и операциям из assembly.yaml."""

from __future__ import annotations

import fcntl
from functools import cache
from io import BytesIO
from typing import Annotated, Any

from datum.tools.guide_page import cut_csv, image_uri, page as guide_page
from datum.tools.ops_base import Project, _err, _guard, open_project
from datum.tools.registry import Arg, op

__all__ = ["assembly_guide"]

#: Уже собранное — серым, чтобы новая деталь читалась с первого взгляда.
PLACED_COLOUR = "#9099a2"
#: Новая деталь шага, когда её собственный цвет серый или не задан.
NEW_COLOUR = "#f2a93b"
PAPER = (243, 244, 238)
#: На сколько деталь отведена на картинке «до» — доля её наибольшего размера.
LIFT_SHARE = 0.7
#: …но не меньше этого, мм: мелкую шайбу иначе не видно отдельно от места.
LIFT_MIN_MM = 12.0

_WORDS = {"+Z": "снизу вверх", "-Z": "сверху вниз", "+X": "вдоль +X", "-X": "вдоль −X",
          "+Y": "вдоль +Y", "-Y": "вдоль −Y"}

# Перестановка осей и знаки. У грани, названной в позе, минимальная высота
# в системе координат рисунка. Координаты модели и проверки пути не меняются.
_WORK_ORIENTATIONS = {
    "upright": ((0, 1, 2), (1, 1, 1)),
    "left-down": ((2, 1, 0), (-1, 1, 1)),
    "right-down": ((2, 1, 0), (1, 1, -1)),
    "front-down": ((0, 2, 1), (1, -1, 1)),
    "rear-down": ((0, 2, 1), (1, 1, -1)),
}
_WORK_LABELS = {
    "upright": "Вертикально",
    "left-down": "Левой стороной вниз",
    "right-down": "Правой стороной вниз",
    "front-down": "Передней стороной вниз",
    "rear-down": "Задней стороной вниз",
}


def _rgb(colour: str) -> list[int]:
    return [int(colour.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]


def _mute_rgb(colour: str, mix: float = 0.30) -> list[int]:
    """Слегка приглушить цвет SKU для уже установленных деталей (сохраняя узнаваемость типоразмера)."""
    r, g, b = _rgb(colour)
    lum = 0.3 * r + 0.59 * g + 0.11 * b
    return [int(round(c * (1.0 - mix) + lum * mix)) for c in (r, g, b)]


def _is_grey(colour: str) -> bool:
    r, g, b = _rgb(colour)
    return max(r, g, b) - min(r, g, b) < 40


def _step_text(n: int, name: str, step, bought_part: bool) -> str:
    """Что сделать на шаге — одной-двумя фразами."""
    bought = " (покупная или готовая деталь)" if bought_part else ""
    if n == 1:
        text = f"Основание — «{name}»{bought}. Положите его перед собой: в него встаёт остальное."
    elif step is None or not step.insert:
        text = (f"Поставьте «{name}»{bought} на место. Направление вставки в проекте не "
                f"объявлено — смотрите картинку.")
    else:
        key = step.insert[0].upper()
        way = _WORDS.get(key, f"по {key}") if step.work_pose == "upright" else "по стрелке"
        if step.method == "snap":
            text = (f"Вдавите «{name}»{bought} {way} до щелчка: это защёлка, она заходит "
                    f"с усилием и прогибом.")
        else:
            text = f"Вставьте «{name}»{bought} {way} до упора: деталь входит свободно, без усилия."
        if len(step.insert) > 1 and step.work_pose == "upright":
            text += f" Можно и иначе: {', '.join(k.upper() for k in step.insert[1:])}."
    return text


def _joint_note(joint) -> str:
    lo, hi = joint.limits
    motion = "поворачивается" if joint.kind == "revolute" else "ходит"
    unit = "°" if joint.kind == "revolute" else "мм"
    return (f"Деталь {motion} в пределах {lo:g}…{hi:g} {unit}. "
            "Проверьте рукой, что ход свободен.")


@op("assembly_guide", cli_name="guide", group="сборка", isolate=True, danger="mutates",
    title="Сборочная инструкция в картинках",
    summary=("Инструкция из порядка assembly.yaml с картинками до и после установки. "
             "Включает раскрой для Stock, подготовку, инструкции шага, инструменты, "
             "крепёж и контроль по месту. Записывает автономный output/guide/index.html, "
             "картинки шагов и cut-list.csv при наличии заготовок."))
async def assembly_guide(
    project: Project,
    title: Annotated[str, Arg(help="заголовок страницы; пусто — имя проекта")] = "",
) -> dict[str, Any]:
    def run():
        import numpy as np
        from PIL import Image

        from datum.checks.motion import direction as parse_direction
        from datum.doc.connections import FASTENER_KINDS
        from datum.fab.cut_plan import plan
        from datum.fab.sheet_plan import plan_sheets
        from datum.fab.sku import assign_skus
        from datum.fab.stock import cut_rows
        from datum.geom.convert import vertices_faces
        from datum.io.export import _atomic_bytes
        from datum.viz.fasteners3d import build_guide_glb
        from datum.viz.render import render_views

        pr = open_project(project)
        order = [n for n in pr.assembly.order if n in pr.parts]
        if not order:
            return _err("порядок сборки не записан: в assembly.yaml нет order (детали в том "
                        "порядке, в каком их ставят) — инструкцию вывести не из чего")
        stock_parts = [name for name, part in pr.parts.items() if part.stock]
        built = pr.build(list(dict.fromkeys([*order, *stock_parts])))
        broken = [r.line() for r in built.values() if not r.ok]
        if broken:
            return _err("не собрались детали:\n" + "\n".join(broken))
        cut = cut_rows(pr, built)
        cut_plan = plan(pr, cut)
        sheet_plan = plan_sheets(pr, cut)
        sku_map = assign_skus(pr, built)
        glb_bytes, glb_meta = build_guide_glb(pr, built, sku_map)
        pending = list(dict.fromkeys(p.measure_hint or p.name for p in pr.params.unknowns if p.blocking))
        meshes = {n: vertices_faces(built[n].solid.manifold) for n in order}

        # Куда отведена деталь на картинке «до» — против вставки.
        lifts: dict[str, np.ndarray] = {}
        for n in order[1:]:
            step = pr.assembly.steps.get(n)
            if step is None or not step.insert:
                continue
            v = meshes[n][0]
            reach = min(step.distance,
                        max(LIFT_SHARE * float(np.max(v.max(0) - v.min(0))), LIFT_MIN_MM))
            lifts[n] = -np.asarray(parse_direction(step.insert[0]), float) * reach

        minmax = {name: (mesh[0].min(0), mesh[0].max(0)) for name, mesh in meshes.items()}

        def frame_for(names):
            boxes = [minmax[n] for n in names] + [
                (minmax[n][0] + lifts[n], minmax[n][1] + lifts[n]) for n in names if n in lifts]
            return (tuple(np.min([lo for lo, _ in boxes], axis=0)),
                    tuple(np.max([hi for _, hi in boxes], axis=0)))

        scopes = {name: pr.assembly.steps[name].work_scope for name in order}
        has_work_view = any(step.work_pose != "upright" or step.work_scope
                            for step in pr.assembly.steps.values())

        @cache
        def visible_order(scope: str) -> list[str]:
            if not scope:
                return order
            return [name for name in order
                    if scopes[name] == scope or scopes[name].startswith(scope + "/")]

        @cache
        def common_frame(scope: str):
            visible = visible_order(scope)
            last_common = max((i for i, name in enumerate(visible)
                               if pr.assembly.steps[name].frame == "assembly"), default=len(visible) - 1)
            return frame_for(visible[:last_common + 1])

        def work_points(points, pose: str):
            axes, signs = _WORK_ORIENTATIONS[pose]
            return np.asarray(points)[..., list(axes)] * signs

        def picture(placed: list[str], new: str, shift, arrow, frame, step) -> bytes:
            verts, faces, colours, offset = [], [], [], 0
            for n in [*placed, new]:
                v, f = meshes[n]
                sku_col = sku_map.color_of(n, default=NEW_COLOUR)
                rgb = _rgb(sku_col) if n == new else _mute_rgb(sku_col, 0.32)
                verts.append(v + shift if n == new and shift is not None else v)
                faces.append(np.asarray(f, np.int64) + offset)
                colours.append(np.tile(rgb, (len(f), 1)))
                offset += len(v)
            cameras = {"rear-left": ((-1.0, 1.0, 1.0), (0.0, 0.0, 1.0))}
            if step.work_pose != "upright":
                rotated = work_points(frame, step.work_pose)
                frame = (rotated.min(0), rotated.max(0))
                if arrow:
                    start, end, _ = arrow
                    arrow = (work_points(start, step.work_pose), work_points(end, step.work_pose), "")
            return render_views(work_points(np.vstack(verts), step.work_pose), np.vstack(faces), title=new,
                               face_colors=np.vstack(colours), tile=520, cameras=cameras,
                               views=("rear-left" if step.view == "rear-left" else "изометрия",),
                               frame=frame, arrows=(arrow,) if arrow else (),
                               annotations=False, background=PAPER, arrow_color=(17, 96, 65))

        out_dir = pr.root / "output" / "guide"
        heading = title.strip() or str(pr.manifest.get("name") or pr.root.name)
        steps: list[dict] = []
        frames: list[list[tuple[str, str]]] = []
        images: dict[str, bytes] = {}
        reference = (pr.root / "reference").resolve()
        lines = [f"инструкция «{heading}»: шагов {len(order)}"]
        for k, name in enumerate(order):
            step = pr.assembly.steps[name]
            joint = pr.assembly.joints.get(name)
            part = pr.parts[name]
            notes = list(step.instructions) if step else []
            text = " ".join(notes) or _step_text(k + 1, name, step, not part.printed and not part.stock)
            joint_note = _joint_note(joint) if joint else ""
            if joint_note:
                text += " " + joint_note
            views = []
            if step.work_image:
                image = (reference / step.work_image).resolve()
                if not image.is_relative_to(reference) or not image.is_file():
                    return _err(f"{name}: не найден рисунок reference/{step.work_image}")
                views.append(("Рабочее положение", image.read_bytes()))
            else:
                visible = visible_order(step.work_scope)
                placed = [n for n in order[:k] if n in visible]
                frame = frame_for([*placed, name]) if step.frame == "step" else common_frame(step.work_scope)
                if placed and name in lifts:
                    v = meshes[name][0]
                    centre = (v.min(0) + v.max(0)) / 2
                    arrow = (tuple(centre + lifts[name]), tuple(centre), step.insert[0].upper())
                    views.append(("Перед установкой", picture(
                        placed, name, lifts[name], arrow, frame, step)))
                views.append(("На месте" if placed else "Основание", picture(
                    placed, name, None, None, frame, step)))
            frames.append([(label, image_uri(png)) for label, png in views])
            tiles = [Image.open(BytesIO(png)).convert("RGB") for _, png in views]
            sheet = Image.new("RGB", (sum(t.width for t in tiles), max(t.height for t in tiles)),
                              PAPER)
            x = 0
            for t in tiles:
                sheet.paste(t, (x, 0))
                x += t.width
            file = f"step-{k + 1:02d}.png"
            buf = BytesIO()
            sheet.save(buf, "PNG", optimize=True)
            images[file] = buf.getvalue()
            rel = str((out_dir / file).relative_to(pr.root))
            # Собираем крепёж шага (суммируем по одинаковым label среди connections, затем без двойного счёта с hardware).
            step_hw = dict(step.hardware) if step else {}
            step_conns = [c for c in glb_meta["connections"] if c["step"] == k + 1]
            conn_hw_totals: dict[str, int] = {}
            for c in step_conns:
                if c["kind"] in FASTENER_KINDS:
                    lbl = c["label"]
                    conn_hw_totals[lbl] = conn_hw_totals.get(lbl, 0) + len(c.get("positions", []))
            for lbl, qty in conn_hw_totals.items():
                step_hw[lbl] = max(step_hw.get(lbl, 0), qty)
            sku = sku_map.by_part.get(name)
            steps.append({"n": k + 1, "part": name, "text": text, "file": file,
                          "instructions": notes, "joint_note": joint_note,
                          "tools": list(step.tools) if step else [],
                          "hardware": step_hw,
                          "connections": step_conns,
                          "sku_code": sku.code if sku else "",
                          "sku_color": sku.color if sku else NEW_COLOUR,
                          "verify": step.verify if step else "",
                          "work_pose": _WORK_LABELS[step.work_pose] if has_work_view else "",
                          "work_pose_key": step.work_pose if step else "upright",
                          "lift_vec": [round(float(v), 2) for v in lifts[name]] if name in lifts else [0.0, 0.0, 0.0],
                          "on_site": part.stock.on_site if part.stock else "",
                          "method": step.method if step and k else "",
                          "insert": list(step.insert) if step else [],
                          "image": {"path": rel}})
            lines.append(f"  {k + 1}. {name}: {text}")
        unlisted = sorted(pr.assembly.unlisted(list(pr.parts)))
        page = out_dir / "index.html"
        csv_file = out_dir / "cut-list.csv"
        tools = list(dict.fromkeys(tool for step in steps for tool in step["tools"]))
        scene_data = {
            "title": heading,
            "parts": glb_meta["parts"],
            "connections": glb_meta["connections"],
            "sku": glb_meta["sku"],
            "steps": [
                {
                    "n": s["n"],
                    "part": s["part"],
                    "part_node": f"part::{s['part']}",
                    "work_pose_key": s["work_pose_key"],
                    "lift_vec": s["lift_vec"],
                    "on_site": s["on_site"],
                    "fasteners": [c for c in s["connections"] if c["kind"] in FASTENER_KINDS],
                    "glues": [c for c in s["connections"] if c["kind"] == "glue"],
                }
                for s in steps
            ],
        }
        body = guide_page(
            heading, steps, frames, pr.assembly, cut, cut_plan, pending, unlisted, tools,
            sku_map=sku_map, sheet_plan=sheet_plan, glb_bytes=glb_bytes, scene_data=scene_data,
        )
        lock = pr.root / ".datum" / "assembly-guide.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        with lock.open("ab") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            for file, data in images.items():
                _atomic_bytes(out_dir / file, lambda p, data=data: p.write_bytes(data))
            if cut:
                _atomic_bytes(csv_file, lambda p: p.write_bytes(cut_csv(cut)))
            else:
                csv_file.unlink(missing_ok=True)
            _atomic_bytes(page, lambda p: p.write_bytes(body.encode("utf-8")))
            for stale in out_dir.glob("step-*.png"):
                if stale.name not in images:
                    stale.unlink(missing_ok=True)
        rel_page = str(page.relative_to(pr.root))
        lines.append(f"страница: {rel_page} (открывается без сети)")
        if cut:
            lines.append(f"раскрой: {csv_file.relative_to(pr.root)}")
        on_site = [name for row in cut for name in row["names"] if row["on_site"]]
        if on_site:
            lines.append(f"режут по месту, не заранее: {', '.join(on_site)}")
        if unlisted:
            lines.append(f"не в порядке сборки, шага нет: {', '.join(unlisted)}")
        if pending:
            lines.append("замеры перед раскроем: " + " / ".join(pending))
        if cut_plan and cut_plan["missing"]:
            lines.append(f"позиции без измеренного остатка: {len(cut_plan['missing'])}")
        return {"title": heading, "steps": [{k: v for k, v in s.items() if k != "file"}
                                            for s in steps],
                "page": rel_page, "unlisted": unlisted,
                "cut_list": str(csv_file.relative_to(pr.root)) if cut else None,
                "hardware": pr.assembly.hardware_totals(), "pending": pending,
                "cut_plan": cut_plan, "sheet_plan": sheet_plan,
                "sku": sku_map.as_dict(), "report": "\n".join(lines)}

    return _guard(run)
