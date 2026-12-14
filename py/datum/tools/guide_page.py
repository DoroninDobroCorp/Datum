"""HTML-инструкция с автономным 3D-плеером, палитрой типоразмеров SKU, SVG-раскроем и шагами."""

from __future__ import annotations

from base64 import b64encode
import csv
from functools import cache
from html import escape
from io import StringIO
import json
from pathlib import Path

from datum.fab.stock import ON_SITE_RESERVE_MM, size_label, when_label
from datum.viz.cut_svg import board_cut_svg, sheet_cut_svg

CUT_HEADERS = ("Детали", "Шт.", "Материал", "Профиль", "Размеры, мм", "Обработка", "Когда резать")
# Подпись к детали «по месту»: замер и рез идут на шаге, после установки и разметки осей.
ON_SITE_LABEL = "Замерьте на месте и отрежьте до крепления:"

CSP_POLICY = (
    "default-src 'none'; img-src data: blob:; style-src 'unsafe-inline'; "
    "script-src 'unsafe-inline'; connect-src data: blob:"
)


@cache
def _viewer_bundle_js() -> str:
    """Прочитать локально собранный автономный бандл Three.js (`assets/guide/viewer.js`)."""
    bundle = Path(__file__).resolve().parents[1] / "assets" / "guide" / "viewer.js"
    if not bundle.is_file():
        return ""
    return bundle.read_text(encoding="utf-8")


def _safe_inline_json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def _safe_inline_script(js: str) -> str:
    return js.replace("</script", "<\\/script")


def _text_fg(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return "#ffffff"
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return "#161b20" if (0.299 * r + 0.587 * g + 0.114 * b) > 165 else "#ffffff"


def _sku_badge(code: str, color: str) -> str:
    if not code:
        return ""
    fg = _text_fg(color)
    return (
        f'<span class="sku-badge" data-sku-highlight="{escape(code)}" '
        f'style="background:{escape(color)};color:{fg}">{escape(code)}</span>'
    )


def _list(items, *, ordered: bool = False) -> str:
    tag = "ol" if ordered else "ul"
    return f"<{tag}>" + "".join(f"<li>{escape(item)}</li>" for item in items) + f"</{tag}>"


def _section(title: str, contents: str, *, cls: str = "") -> str:
    attr = f' class="{escape(cls)}"' if cls else ""
    return f"<section{attr}><h2>{escape(title)}</h2>{contents}</section>"


def _table(headers, rows, *, raw_first_col: bool = False) -> str:
    head = "".join(f'<th scope="col">{escape(h)}</th>' for h in headers)
    body_rows = []
    for row in rows:
        cells = []
        for idx, v in enumerate(row):
            cell_html = str(v) if (raw_first_col and idx == 0) else escape(str(v))
            cells.append(f"<td>{cell_html}</td>")
        body_rows.append("<tr>" + "".join(cells) + "</tr>")
    return f'<div class="table"><table><thead><tr>{head}</tr></thead><tbody>{"".join(body_rows)}</tbody></table></div>'


def cut_cells(row: dict) -> tuple:
    return (", ".join(row["names"]), row["count"], row["material"], row["profile"],
            size_label(row), row["operation"], when_label(row))


def cut_csv(rows: list[dict]) -> bytes:
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(CUT_HEADERS)
    for row in rows:
        cells = cut_cells(row)
        # При открытии CSV в табличной программе имена и инструкции остаются текстом.
        writer.writerow("'" + v if isinstance(v, str) and
                        v.lstrip().startswith(("=", "+", "-", "@")) else v for v in cells)
    return stream.getvalue().encode("utf-8-sig")


def image_uri(png: bytes) -> str:
    return "data:image/png;base64," + b64encode(png).decode("ascii")


def _length_reserve(row: dict) -> str:
    """Сколько отвести на доске: расчётная длина плюс запас; окончательный рез — по замеру."""
    length = row["dimensions_mm"].get("длина")
    if not isinstance(length, (int, float)):
        return ""
    reserve = ON_SITE_RESERVE_MM
    return (f" Отведите на доске {length + reserve:g} мм (расчётная {length:g} + {reserve:g} мм запаса), "
            "окончательный рез по замеру на сборке.")


def _step_connections_html(step: dict) -> str:
    conns = step.get("connections") or []
    if not conns:
        return ""
    items = []
    for c in conns:
        if c.get("kind") == "glue":
            pat = c.get("pattern", "zig_zag")
            area = c.get("area_mm2", 0)
            grams = c.get("glue_grams", 0)
            items.append(
                f"Клей {escape(str(c.get('adhesive', 'PVA_D3')))} к «{escape(str(c.get('against', '')))}» "
                f"({escape(pat)}, пятно {area:g} мм², расход ≈ {grams:g} г)"
            )
        else:
            pts = c.get("positions") or []
            pilot = c.get("pilot_d_mm")
            pilot_txt = f", сверло Ø{pilot:g} мм" if pilot else ""
            pts_txt = "; ".join(f"({p[0]:g}, {p[1]:g}, {p[2]:g})" for p in pts[:6])
            if len(pts) > 6:
                pts_txt += " …"
            items.append(
                f"{escape(str(c.get('label', c.get('id', ''))))} ×{len(pts)} "
                f"в «{escape(str(c.get('against', '')))}»{pilot_txt}"
                + (f" — точки мм: {pts_txt}" if pts_txt else "")
            )
    return '<div class="conn-box"><strong>Соединения шага:</strong><ul>' + "".join(
        f"<li>{it}</li>" for it in items
    ) + "</ul></div>"


def _step_block(step: dict, frames: list[tuple[str, str]], total: int, *, has_3d: bool = False) -> str:
    n, name = step["n"], escape(step["part"])
    badge = _sku_badge(step.get("sku_code", ""), step.get("sku_color", ""))
    jump = (
        f' <button type="button" class="btn-mini" data-step-jump="{n}">▶ В 3D</button>'
        if has_3d else ""
    )
    pictures = "".join(f'<figure><img src="{uri}" alt="{escape(label)} · {name}">'
                       f'<figcaption>{escape(label)}</figcaption></figure>' for label, uri in frames)
    # Пометка стоит первой, до текста шага: порядок шага (поставить, отметить оси, замерить,
    # отрезать, закрепить) в тексте шага сохраняется.
    note = (f'<p class="on-site"><strong>{ON_SITE_LABEL}</strong> '
            f'{escape(step["on_site"])}</p>') if step.get("on_site") else ""
    instructions = (_list(step["instructions"], ordered=True) if step["instructions"]
                    else f'<p>{escape(step["text"])}</p>')
    if step.get("joint_note") and step["instructions"]:
        instructions += f'<p>{escape(step["joint_note"])}</p>'
    details = []
    if step.get("work_pose"):
        details.append(("Рабочее положение", step["work_pose"]))
    if step["tools"]:
        details.append(("Инструменты", ", ".join(step["tools"])))
    if step["hardware"]:
        details.append(("Крепёж", ", ".join(f"{item} ×{qty}" for item, qty in step["hardware"].items())))
    if step["verify"]:
        details.append(("Проверьте", step["verify"]))
    meta = ("<dl>" + "".join(f"<div><dt>{label}</dt><dd>{escape(text)}</dd></div>"
                            for label, text in details) + "</dl>") if details else ""
    conns_html = _step_connections_html(step)
    return (f'<section class="step" id="step-{n}"><div class="step-label">Шаг {n} из {total}{jump}</div>'
            f'<h2>{badge}{name}</h2>{note}{instructions}{conns_html}{meta}'
            f'<div class="frames frames-{len(frames)}">{pictures}</div></section>')


def _viewer_block() -> str:
    return """<section class="viewer-card" id="datum-3d-stage" aria-label="Интерактивная 3D-инструкция">
  <div class="viewer-bar">
    <div class="viewer-nav">
      <button type="button" data-role="prev" title="Предыдущий шаг">←</button>
      <strong data-role="step-counter">Загрузка 3D-сцены…</strong>
      <button type="button" data-role="next" title="Следующий шаг">→</button>
      <span class="phase-pill" data-role="phase-badge">Готово</span>
    </div>
    <div class="viewer-actions">
      <button type="button" data-role="play">▶ Анимация</button>
      <button type="button" data-role="replay" title="Повторить шаг">↻</button>
      <select data-role="speed" aria-label="Скорость анимации">
        <option value="0.5">0.5×</option>
        <option value="1" selected>1×</option>
        <option value="1.5">1.5×</option>
      </select>
      <button type="button" class="xray-btn" data-role="xray" aria-pressed="false">Рентген крепежа (X-Ray)</button>
      <select data-role="color-mode" aria-label="Режим раскраски">
        <option value="sku" selected>По типоразмерам (SKU)</option>
        <option value="step">Акцент шага (серый + цвет)</option>
        <option value="natural">Натуральный материал</option>
      </select>
    </div>
  </div>
  <div class="viewer-canvas-wrap">
    <canvas id="datum-3d-canvas"></canvas>
    <div class="viewer-tooltip" data-role="tooltip"></div>
    <div class="viewer-cams">
      <button type="button" data-cam="iso">Изометрия</button>
      <button type="button" data-cam="front">Спереди</button>
      <button type="button" data-cam="side">Сбоку</button>
      <button type="button" data-cam="top">Сверху</button>
      <button type="button" data-cam="focus">Крупно узел</button>
    </div>
  </div>
  <div class="viewer-scrub">
    <label>Фаза шага <input type="range" min="0" max="100" value="100" data-role="scrubber"></label>
    <span class="viewer-hint">ЛКМ — вращение 360° · ПКМ — панорама · Колесо — масштаб</span>
  </div>
  <noscript><p class="viewer-fallback">Интерактивный 3D-плеер требует JavaScript. Ниже доступны статические схемы всех шагов.</p></noscript>
</section>"""


def _sku_legend_html(sku_map) -> str:
    if sku_map is None or not sku_map.groups:
        return ""
    items = []
    for g in sku_map.groups:
        badge = _sku_badge(g.code, g.color)
        names = ", ".join(g.parts)
        items.append(
            f'<div class="sku-item" data-sku-highlight="{escape(g.code)}">'
            f'{badge}<div><strong>{escape(names)}</strong> '
            f'<span class="sku-cnt">×{g.count}</span>'
            f'<div class="sku-sub">{escape(g.label)}</div></div></div>'
        )
    return '<div class="sku-grid">' + "".join(items) + "</div>"


def page(title: str, steps: list[dict], frames: list[list[tuple[str, str]]],
         assembly, cut: list[dict], cut_plan: dict | None, pending: list[str],
         unlisted: list[str], tools: list[str], *,
         sku_map=None, sheet_plan: dict | None = None,
         glb_bytes: bytes | None = None, scene_data: dict | None = None) -> str:
    sections = []
    hardware = assembly.hardware_totals()
    has_3d = bool(glb_bytes and scene_data and _viewer_bundle_js())

    if has_3d:
        sections.append(_viewer_block())

    if sku_map is not None and sku_map.groups:
        sections.append(_section(
            "Цветовая маркировка типоразмеров (SKU)",
            "<p>Одинаковые по размеру и форме детали окрашены одним цветом; разные типоразмеры — своими цветами.</p>"
            + _sku_legend_html(sku_map),
        ))

    if pending:
        sections.append(_section("Замеры перед раскроем", _list(pending)))
    if cut:
        # Встроенная копия скачивается и из отдельно переданного HTML.
        uri = b64encode(cut_csv(cut)).decode("ascii")
        link = f'<a class="download" download="cut-list.csv" href="data:text/csv;base64,{uri}">Скачать CSV</a>'
        cut_table_rows = []
        for row in cut:
            cells = list(cut_cells(row))
            if sku_map is not None and row["names"]:
                first_sku = sku_map.by_part.get(row["names"][0])
                if first_sku is not None:
                    cells[0] = _sku_badge(first_sku.code, first_sku.color) + escape(str(cells[0]))
                else:
                    cells[0] = escape(str(cells[0]))
            else:
                cells[0] = escape(str(cells[0]))
            cut_table_rows.append(tuple(cells))
        sections.append(_section(
            "Карта раскроя",
            _table(CUT_HEADERS, cut_table_rows, raw_first_col=True) + link,
        ))
    # Блок появляется только тогда, когда хотя бы одну деталь режут по месту.
    on_site = [row for row in cut if row["on_site"]]
    if on_site:
        sections.append(_section("Детали, которые режут по месту", _list(
            f"{', '.join(row['names'])} · {when_label(row)} · что замерить: {row['on_site']}."
            + _length_reserve(row) for row in on_site)))
    if cut_plan:
        contents = f"<p>Пропил {cut_plan['kerf_mm']:g} мм, торцовка {cut_plan['trim_mm']:g} мм на доску.</p>"
        if cut_plan["boards"]:
            contents += _table(("Доска", "Резы, мм", "Остаток, мм"), (
                (board["id"], ", ".join(f"{c['name']} {c['length_mm']:g}"
                                        + (" · не пилить заранее" if c["on_site"] else "")
                                        for c in board["cuts"]),
                 f"{board['left_mm']:g}") for board in cut_plan["boards"]
            ))
            svgs = "".join(
                board_cut_svg(b, cut_plan["kerf_mm"], cut_plan["trim_mm"], sku_map=sku_map)
                for b in cut_plan["boards"]
            )
            contents += f'<div class="cut-diagrams">{svgs}</div>'
        if cut_plan["missing"]:
            contents += "<p><strong>Требуют подтверждённого остатка</strong></p>"
            contents += _list(f"{c['name']} · {c['source']} · {c['length_mm']:g} мм"
                              + (" · не пилить заранее" if c["on_site"] else "")
                              for c in cut_plan["missing"])
        sections.append(_section("Раскладка по остаткам", contents))
    if sheet_plan:
        s_contents = (
            f"<p>Гильотинный 2D-раскрой листов (пропил {sheet_plan['kerf_mm']:g} мм, "
            f"обрезка кромок {sheet_plan['trim_mm']:g} мм).</p>"
        )
        if sheet_plan["sheets"]:
            s_contents += "".join(
                sheet_cut_svg(sh, sheet_plan["kerf_mm"], sheet_plan["trim_mm"], sku_map=sku_map)
                for sh in sheet_plan["sheets"]
            )
        if sheet_plan["missing"]:
            s_contents += "<p><strong>Не поместились на доступные листы</strong></p>"
            s_contents += _list(
                f"{c['name']} · {c['source']} · {c['length_mm']:g} × {c['width_mm']:g} мм"
                for c in sheet_plan["missing"]
            )
        sections.append(_section("Раскрой листов 2D", s_contents))
    if hardware or tools:
        contents = "<p><strong>Инструменты.</strong> " + escape(", ".join(tools)) + "</p>" if tools else ""
        if hardware:
            contents += _table(("Крепёж", "Шт."), hardware.items())
        sections.append(_section("Подготовьте к сборке", contents))
    if assembly.prepare:
        sections.append(_section("Подготовка деталей", _list(assembly.prepare, ordered=True)))
    sections.extend(
        _step_block(step, views, len(steps), has_3d=has_3d)
        for step, views in zip(steps, frames, strict=True)
    )
    if assembly.finish:
        sections.append(_section("После сборки", _list(assembly.finish, ordered=True)))
    if unlisted:
        sections.append(_section("Детали вне порядка сборки", _list(unlisted)))

    embedded_scripts = ""
    if has_3d and glb_bytes is not None and scene_data is not None:
        glb_b64 = b64encode(glb_bytes).decode("ascii")
        embedded_scripts = (
            f'\n<script id="datum-guide-data" type="application/json">{_safe_inline_json(scene_data)}</script>'
            f'\n<script id="datum-guide-glb" type="application/octet-stream">{glb_b64}</script>'
            f'\n<script>{_safe_inline_script(_viewer_bundle_js())}</script>'
        )

    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{CSP_POLICY}">
<title>{escape(title)} · Инструкция по сборке</title>
<style>
  :root {{ font: 16px/1.55 system-ui, sans-serif; color: #21271f; background: #f5f4ee; }}
  * {{ box-sizing: border-box; }}
  body {{ max-width: 1040px; margin: auto; padding: 36px 24px 64px; }}
  header {{ border-bottom: 2px solid #373e32; padding-bottom: 20px; margin-bottom: 22px; }}
  h1 {{ font-family: Georgia, serif; font-size: clamp(2rem, 5.5vw, 3.3rem); line-height: 1.08;
        font-weight: 500; letter-spacing: -.035em; overflow-wrap: anywhere; margin: 4px 0 10px; }}
  h2 {{ font-size: 1.3rem; line-height: 1.25; margin: 0 0 12px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
  p, ul, ol {{ margin: 0 0 12px; }}
  ul, ol {{ padding-left: 1.6em; }}
  li + li {{ margin-top: .3em; }}
  .step-label, .eyebrow {{ color: #4f624c; font-size: .78rem; font-weight: 750;
                          letter-spacing: .08em; text-transform: uppercase; }}
  .step-label {{ margin-bottom: 5px; display: flex; align-items: center; gap: 10px; }}
  section {{ background: #fffefa; border: 1px solid #deded1; border-radius: 12px;
             padding: 20px; margin-bottom: 14px; }}
  section.active-step {{ border-color: #33583c; box-shadow: 0 0 0 2px rgba(51, 88, 60, .14); }}
  .sku-badge {{ display: inline-flex; align-items: center; justify-content: center;
                min-width: 24px; height: 24px; padding: 0 7px; border-radius: 6px;
                font-size: .82rem; font-weight: 800; margin-right: 6px; vertical-align: middle;
                cursor: pointer; }}
  .sku-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px; }}
  .sku-item {{ display: flex; align-items: flex-start; gap: 8px; padding: 10px; border-radius: 8px;
               background: #f5f6f0; border: 1px solid #e3e5da; cursor: pointer; }}
  .sku-item:hover {{ border-color: #4f624c; }}
  .sku-cnt {{ color: #4f624c; font-weight: 700; font-size: .88rem; }}
  .sku-sub {{ font-size: .82rem; color: #52606d; }}
  .viewer-card {{ position: sticky; top: 10px; z-index: 20; padding: 14px; background: #fffefa;
                  border: 1.5px solid #cbd2c3; box-shadow: 0 8px 24px rgba(33, 39, 31, .08); }}
  .viewer-bar {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
                 gap: 8px; margin-bottom: 10px; }}
  .viewer-nav, .viewer-actions {{ display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }}
  .viewer-card button, .viewer-card select, .btn-mini {{
    font: inherit; font-size: .84rem; padding: 5px 10px; border-radius: 7px;
    border: 1px solid #c5ccb9; background: #f4f6ee; color: #21271f; cursor: pointer;
  }}
  .viewer-card button:hover, .btn-mini:hover {{ background: #e6ebdc; }}
  .xray-btn.active {{ background: #1d4ed8; color: #ffffff; border-color: #1e40af; }}
  .phase-pill {{ font-size: .78rem; padding: 3px 9px; border-radius: 999px; background: #e8f0e4; color: #2b4c32; font-weight: 600; }}
  .viewer-canvas-wrap {{ position: relative; border-radius: 9px; overflow: hidden; border: 1px solid #d8ddd0; background: #f3f4ee; }}
  #datum-3d-canvas {{ display: block; width: 100%; height: auto; cursor: grab; }}
  #datum-3d-canvas:active {{ cursor: grabbing; }}
  .viewer-tooltip {{ display: none; position: absolute; left: 10px; top: 10px; padding: 5px 10px;
                     border-radius: 6px; background: rgba(24, 30, 36, .88); color: #fff; font-size: .82rem; pointer-events: none; }}
  .viewer-cams {{ position: absolute; right: 8px; bottom: 8px; display: flex; flex-wrap: wrap; gap: 4px; }}
  .viewer-cams button {{ font-size: .76rem; padding: 3px 8px; background: rgba(255, 254, 250, .92); }}
  .viewer-scrub {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; margin-top: 8px; font-size: .84rem; }}
  .viewer-scrub label {{ display: flex; align-items: center; gap: 8px; flex: 1 1 240px; }}
  .viewer-scrub input[type="range"] {{ flex: 1; }}
  .viewer-hint {{ color: #5d6a59; font-size: .78rem; }}
  .viewer-card.no-webgl .viewer-canvas-wrap, .viewer-card.no-webgl .viewer-scrub {{ display: none; }}
  .conn-box {{ background: #f2f5f7; border-left: 3px solid #4E79A7; padding: 8px 12px; border-radius: 6px; margin: 0 0 12px; font-size: .9rem; }}
  .conn-box ul {{ margin: 4px 0 0; }}
  .cut-diagrams {{ display: grid; gap: 12px; margin-top: 12px; }}
  .cut-svg {{ width: 100%; height: auto; display: block; border: 1px solid #e2e6dc; border-radius: 8px; background: #ffffff; }}
  .table {{ overflow-x: auto; }}
  table {{ border-collapse: collapse; width: 100%; font-size: .9rem; }}
  th, td {{ padding: .6rem .7rem; border-bottom: 1px solid #deded1; text-align: left;
            vertical-align: top; overflow-wrap: anywhere; }}
  th {{ background: #edf0e6; font-weight: 650; }}
  .download {{ display: inline-block; margin-top: 12px; color: #33583c; }}
  .draft {{ background: #fff3cf; padding: 8px 12px; margin: 12px 0; border-radius: 6px; }}
  .on-site {{ background: #fff3cf; border-left: 4px solid #c98a12; padding: 8px 12px; margin: 0 0 12px;
              border-radius: 6px; }}
  dl {{ margin: 0 0 12px; display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
        gap: 8px; }}
  dl div {{ background: #f1f2e9; border-radius: 6px; padding: 8px 10px; }}
  dt {{ font-weight: 700; font-size: .8rem; color: #4c5c49; }}
  dd {{ margin: 0; }}
  .frames {{ display: grid; gap: 10px; grid-template-columns: repeat(2, minmax(0, 1fr)); }}
  figure {{ margin: 0; min-width: 0; }}
  img {{ display: block; width: 100%; height: auto; border-radius: 7px; }}
  figcaption {{ color: #495745; margin-top: 5px; font-size: .86rem; }}
  @media (max-width: 600px) {{
    body {{ padding: 20px 12px; }}
    section {{ padding: 14px; }}
    .viewer-card {{ position: static; }}
    .frames {{ grid-template-columns: 1fr; }}
  }}
  @media print {{
    :root, section {{ color: #171717; background: white; }}
    body {{ max-width: none; padding: 0; }}
    section {{ border: 0; border-top: 1px solid #aaa; border-radius: 0; padding: 10px 0; }}
    .viewer-card, .btn-mini, .download {{ display: none !important; }}
    .step, tr {{ break-inside: avoid; }}
    h2 {{ break-after: avoid; }}
    thead {{ display: table-header-group; }}
    img {{ height: auto; max-height: 79mm; object-fit: contain; object-position: left; }}
  }}
</style></head><body>
<header><div class="eyebrow">Инструкция по сборке</div><h1>{escape(title)}</h1>
<div>Шагов сборки · {len(steps)}</div>
{'<div class="draft"><strong>Эскиз. Перед распилом подтвердите замеры и остатки.</strong></div>'
 if pending or (cut_plan and cut_plan["missing"]) or (sheet_plan and sheet_plan["missing"]) else ''}
{f'<p>{escape(assembly.intro)}</p>' if assembly.intro else ''}
<p>Детали одного типоразмера (SKU) окрашены одним цветом; на текущем шаге новая деталь показана в полной яркости.</p>
</header>
{''.join(sections)}{embedded_scripts}
</body></html>
"""
