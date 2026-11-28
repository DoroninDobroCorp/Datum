"""HTML-инструкция с подготовкой, ведомостью и монтажными шагами."""

from __future__ import annotations

from base64 import b64encode
import csv
from html import escape
from io import StringIO

from datum.fab.stock import size_label


def _list(items, *, ordered: bool = False) -> str:
    tag = "ol" if ordered else "ul"
    return f"<{tag}>" + "".join(f"<li>{escape(item)}</li>" for item in items) + f"</{tag}>"


def _section(title: str, contents: str) -> str:
    return f"<section><h2>{escape(title)}</h2>{contents}</section>"


def _table(headers, rows) -> str:
    head = "".join(f'<th scope="col">{escape(h)}</th>' for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in row) + "</tr>"
                   for row in rows)
    return f'<div class="table"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


CUT_HEADERS = ("Детали", "Шт.", "Материал", "Профиль", "Размеры, мм", "Обработка")


def cut_cells(row: dict) -> tuple:
    return (", ".join(row["names"]), row["count"], row["material"], row["profile"],
            size_label(row), row["operation"])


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


def _step_block(step: dict, frames: list[tuple[str, str]], total: int) -> str:
    n, name = step["n"], escape(step["part"])
    pictures = "".join(f'<figure><img src="{uri}" alt="{escape(label)} · {name}">'
                       f'<figcaption>{escape(label)}</figcaption></figure>' for label, uri in frames)
    instructions = (_list(step["instructions"], ordered=True) if step["instructions"]
                    else f'<p>{escape(step["text"])}</p>')
    if step.get("joint_note") and step["instructions"]:
        instructions += f'<p>{escape(step["joint_note"])}</p>'
    details = []
    if step["tools"]:
        details.append(("Инструменты", ", ".join(step["tools"])))
    if step["hardware"]:
        details.append(("Крепёж", ", ".join(f"{item} ×{qty}" for item, qty in step["hardware"].items())))
    if step["verify"]:
        details.append(("Проверьте", step["verify"]))
    meta = ("<dl>" + "".join(f"<div><dt>{label}</dt><dd>{escape(text)}</dd></div>"
                            for label, text in details) + "</dl>") if details else ""
    return (f'<section class="step" id="step-{n}"><div class="step-label">Шаг {n} из {total}</div>'
            f'<h2>{name}</h2>{instructions}{meta}'
            f'<div class="frames frames-{len(frames)}">{pictures}</div></section>')


def page(title: str, steps: list[dict], frames: list[list[tuple[str, str]]],
         assembly, cut: list[dict], cut_plan: dict | None, pending: list[str],
         unlisted: list[str], tools: list[str]) -> str:
    sections = []
    hardware = assembly.hardware_totals()
    if pending:
        sections.append(_section("Замеры перед раскроем", _list(pending)))
    if cut:
        # Встроенная копия скачивается и из отдельно переданного HTML.
        uri = b64encode(cut_csv(cut)).decode("ascii")
        link = f'<a class="download" download="cut-list.csv" href="data:text/csv;base64,{uri}">Скачать CSV</a>'
        sections.append(_section("Карта раскроя", _table(CUT_HEADERS, map(cut_cells, cut)) + link))
    if cut_plan:
        contents = f"<p>Пропил {cut_plan['kerf_mm']:g} мм, торцовка {cut_plan['trim_mm']:g} мм на доску.</p>"
        if cut_plan["boards"]:
            contents += _table(("Доска", "Резы, мм", "Остаток, мм"), (
                (board["id"], ", ".join(f"{c['name']} {c['length_mm']:g}" for c in board["cuts"]),
                 f"{board['left_mm']:g}") for board in cut_plan["boards"]
            ))
        if cut_plan["missing"]:
            contents += "<p><strong>Требуют подтверждённого остатка</strong></p>"
            contents += _list(f"{c['name']} · {c['source']} · {c['length_mm']:g} мм"
                              for c in cut_plan["missing"])
        sections.append(_section("Раскладка по остаткам", contents))
    if hardware or tools:
        contents = "<p><strong>Инструменты.</strong> " + escape(", ".join(tools)) + "</p>" if tools else ""
        if hardware:
            contents += _table(("Крепёж", "Шт."), hardware.items())
        sections.append(_section("Подготовьте к сборке", contents))
    if assembly.prepare:
        sections.append(_section("Подготовка деталей", _list(assembly.prepare, ordered=True)))
    sections.extend(_step_block(step, views, len(steps)) for step, views in zip(steps, frames, strict=True))
    if assembly.finish:
        sections.append(_section("После сборки", _list(assembly.finish, ordered=True)))
    if unlisted:
        sections.append(_section("Детали вне порядка сборки", _list(unlisted)))

    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<title>{escape(title)} · Инструкция по сборке</title>
<style>
  :root {{ font: 16px/1.55 system-ui, sans-serif; color: #21271f; background: #f5f4ee; }}
  * {{ box-sizing: border-box; }}
  body {{ max-width: 1000px; margin: auto; padding: 42px 24px 64px; }}
  header {{ border-bottom: 2px solid #373e32; padding-bottom: 22px; margin-bottom: 24px; }}
  h1 {{ font-family: Georgia, serif; font-size: clamp(2rem, 6vw, 3.5rem); line-height: 1.08;
        font-weight: 500; letter-spacing: -.035em; overflow-wrap: anywhere; margin: 4px 0 10px; }}
  h2 {{ font-size: 1.32rem; line-height: 1.2; margin: 0 0 12px; }}
  p, ul, ol {{ margin: 0 0 12px; }}
  ul, ol {{ padding-left: 1.6em; }}
  li + li {{ margin-top: .3em; }}
  .step-label, .eyebrow {{ color: #4f624c; font-size: .78rem; font-weight: 750;
                          letter-spacing: .08em; text-transform: uppercase; }}
  .step-label {{ margin-bottom: 5px; }}
  section {{ background: #fffefa; border: 1px solid #deded1; border-radius: 12px;
             padding: 20px; margin-bottom: 14px; }}
  .table {{ overflow-x: auto; }}
  table {{ border-collapse: collapse; width: 100%; font-size: .9rem; }}
  th, td {{ padding: .6rem .7rem; border-bottom: 1px solid #deded1; text-align: left;
            vertical-align: top; overflow-wrap: anywhere; }}
  th {{ background: #edf0e6; font-weight: 650; }}
  .download {{ display: inline-block; margin-top: 12px; color: #33583c; }}
  .draft {{ background: #fff3cf; padding: 8px 12px; margin: 12px 0; border-radius: 6px; }}
  dl {{ margin: 0 0 12px; display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
        gap: 8px; }}
  dl div {{ background: #f1f2e9; border-radius: 6px; padding: 8px 10px; }}
  dt {{ font-weight: 700; font-size: .8rem; color: #4c5c49; }}
  dd {{ margin: 0; }}
  .frames {{ display: grid; gap: 10px; grid-template-columns: repeat(2, minmax(0, 1fr)); }}
  figure {{ margin: 0; min-width: 0; }}
  img {{ display: block; width: 100%; height: auto; border-radius: 7px; }}
  figcaption {{ color: #495745; margin-top: 5px; font-size: .86rem; }}
  @media (max-width: 550px) {{
    body {{ padding: 24px 12px; }}
    section {{ padding: 14px; }}
    .frames {{ grid-template-columns: 1fr; }}
  }}
  @media print {{
    :root, section {{ color: #171717; background: white; }}
    body {{ max-width: none; padding: 0; }}
    section {{ border: 0; border-top: 1px solid #aaa; border-radius: 0; padding: 10px 0; }}
    .step, tr {{ break-inside: avoid; }}
    h2 {{ break-after: avoid; }}
    thead {{ display: table-header-group; }}
    .download {{ display: none; }}
    img {{ height: auto; max-height: 79mm; object-fit: contain; object-position: left; }}
  }}
</style></head><body>
<header><div class="eyebrow">Инструкция по сборке</div><h1>{escape(title)}</h1>
<div>Шагов сборки · {len(steps)}</div>
{'<div class="draft"><strong>Эскиз. Перед распилом подтвердите замеры и остатки.</strong></div>'
 if pending or (cut_plan and cut_plan["missing"]) else ''}
{f'<p>{escape(assembly.intro)}</p>' if assembly.intro else ''}
<p>Цветом выделена деталь текущего шага. Серым показаны детали, которые уже стоят на месте.</p>
</header>
{''.join(sections)}
</body></html>
"""
