"""Сборочная инструкция по геометрии и операциям из assembly.yaml."""

from __future__ import annotations

import fcntl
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


def _rgb(colour: str) -> list[int]:
    return [int(colour.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]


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
        way = _WORDS.get(key, f"по {key}")
        if step.method == "snap":
            text = (f"Вдавите «{name}»{bought} {way} до щелчка: это защёлка, она заходит "
                    f"с усилием и прогибом.")
        else:
            text = f"Вставьте «{name}»{bought} {way} до упора: деталь входит свободно, без усилия."
        if len(step.insert) > 1:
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
        from datum.fab.cut_plan import plan
        from datum.fab.stock import cut_rows
        from datum.geom.convert import vertices_faces
        from datum.io.export import _atomic_bytes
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

        last_common = max((i for i, name in enumerate(order)
                           if pr.assembly.steps[name].frame == "assembly"), default=len(order) - 1)
        common_frame = frame_for(order[:last_common + 1])

        def picture(placed: list[str], new: str, shift, arrow, frame, view: str) -> bytes:
            verts, faces, colours, offset = [], [], [], 0
            for n in [*placed, new]:
                v, f = meshes[n]
                part = pr.parts[n]
                own = part.color or ""
                colour = PLACED_COLOUR if n != new else (
                    own if not part.stock and own and not _is_grey(own) else NEW_COLOUR)
                verts.append(v + shift if n == new and shift is not None else v)
                faces.append(np.asarray(f, np.int64) + offset)
                colours.append(np.tile(_rgb(colour), (len(f), 1)))
                offset += len(v)
            cameras = {"rear-left": ((-1.0, 1.0, 1.0), (0.0, 0.0, 1.0))}
            return render_views(np.vstack(verts), np.vstack(faces), title=new,
                               face_colors=np.vstack(colours), tile=520, cameras=cameras,
                               views=("rear-left" if view == "rear-left" else "изометрия",),
                               frame=frame, arrows=(arrow,) if arrow else (),
                               annotations=False, background=PAPER, arrow_color=(17, 96, 65))

        out_dir = pr.root / "output" / "guide"
        heading = title.strip() or str(pr.manifest.get("name") or pr.root.name)
        steps: list[dict] = []
        frames: list[list[tuple[str, str]]] = []
        images: dict[str, bytes] = {}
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
            frame = frame_for(order[:k + 1]) if step.frame == "step" else common_frame
            if name in lifts:
                v = meshes[name][0]
                centre = (v.min(0) + v.max(0)) / 2
                arrow = (tuple(centre + lifts[name]), tuple(centre), step.insert[0].upper())
                views.append(("Перед установкой", picture(
                    order[:k], name, lifts[name], arrow, frame, step.view)))
            views.append(("На месте" if k else "Основание", picture(
                order[:k], name, None, None, frame, step.view)))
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
            steps.append({"n": k + 1, "part": name, "text": text, "file": file,
                          "instructions": notes, "joint_note": joint_note,
                          "tools": list(step.tools) if step else [],
                          "hardware": dict(step.hardware) if step else {},
                          "verify": step.verify if step else "",
                          "method": step.method if step and k else "",
                          "insert": list(step.insert) if step else [],
                          "image": {"path": rel}})
            lines.append(f"  {k + 1}. {name}: {text}")
        unlisted = sorted(pr.assembly.unlisted(list(pr.parts)))
        page = out_dir / "index.html"
        csv_file = out_dir / "cut-list.csv"
        tools = list(dict.fromkeys(tool for step in steps for tool in step["tools"]))
        body = guide_page(heading, steps, frames, pr.assembly, cut, cut_plan, pending, unlisted, tools)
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
                "cut_plan": cut_plan, "report": "\n".join(lines)}

    return _guard(run)
