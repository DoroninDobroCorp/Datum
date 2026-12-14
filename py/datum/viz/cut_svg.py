"""Цветные встроенные SVG-диаграммы раскроя 1D-досок и 2D-листов в цветах SKU_PALETTE."""

from __future__ import annotations

from html import escape

__all__ = ["board_cut_svg", "sheet_cut_svg"]


def _text_color_for_bg(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return "#ffffff"
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    return "#161b20" if luma > 165 else "#ffffff"


def board_cut_svg(board: dict, kerf_mm: float, trim_mm: float, *, sku_map=None) -> str:
    """SVG-схема раскроя одной линейной доски/профиля с цветами типоразмеров SKU."""
    W = 760.0
    H = 92.0
    pad_x = 16.0
    bar_y = 26.0
    bar_h = 42.0
    inner_w = W - 2 * pad_x
    total_len = max(float(board["length_mm"]), 1.0)
    scale = inner_w / total_len

    parts_svg: list[str] = [
        f'<svg class="cut-svg" viewBox="0 0 {W:.0f} {H:.0f}" '
        f'role="img" aria-label="Раскрой доски {escape(str(board["id"]))}">',
        f'<text x="{pad_x:.1f}" y="16" font-size="12" font-weight="600" fill="#222a33">'
        f'Доска {escape(str(board["id"]))} ({escape(str(board["source"]))}) — '
        f'{total_len:g} мм · остаток {float(board["left_mm"]):g} мм</text>',
        f'<rect x="{pad_x:.1f}" y="{bar_y:.1f}" width="{inner_w:.1f}" height="{bar_h:.1f}" '
        f'rx="4" fill="#eef1f5" stroke="#9aa4b2" stroke-width="1.2"/>',
    ]

    cursor = 0.0
    if trim_mm > 0:
        tw = max(trim_mm * scale, 2.0)
        parts_svg.append(
            f'<rect x="{pad_x:.1f}" y="{bar_y:.1f}" width="{tw:.1f}" height="{bar_h:.1f}" '
            f'fill="#cfd6df" stroke="#9aa4b2" stroke-width="0.6"/>'
        )
        cursor += trim_mm

    for cut in board.get("cuts", []):
        name = str(cut["name"])
        clen = float(cut["length_mm"])
        color = sku_map.color_of(name) if sku_map is not None else "#4E79A7"
        code = sku_map.code_of(name) if sku_map is not None else ""
        fg = _text_color_for_bg(color)
        x = pad_x + cursor * scale
        w = max(clen * scale, 2.0)
        dash = ' stroke-dasharray="4 2"' if cut.get("on_site") else ""
        parts_svg.append(
            f'<rect x="{x:.1f}" y="{bar_y + 1:.1f}" width="{w:.1f}" height="{bar_h - 2:.1f}" '
            f'rx="2" fill="{escape(color)}" stroke="#1f2933" stroke-width="1"{dash}/>'
        )
        badge = f"[{code}] " if code else ""
        label = f"{badge}{name}" if w > 110 else (f"[{code}] {clen:g}" if code and w > 48 else f"{clen:g}")
        if w > 28:
            parts_svg.append(
                f'<text x="{x + w / 2:.1f}" y="{bar_y + bar_h / 2 + 4:.1f}" text-anchor="middle" '
                f'font-size="11" font-weight="600" fill="{fg}">{escape(label)}</text>'
            )
        if w > 80:
            parts_svg.append(
                f'<text x="{x + w / 2:.1f}" y="{bar_y + bar_h + 15:.1f}" text-anchor="middle" '
                f'font-size="10" fill="#52606d">{clen:g} мм'
                f'{" (по месту)" if cut.get("on_site") else ""}</text>'
            )
        cursor += clen
        if kerf_mm > 0:
            kx = pad_x + cursor * scale
            parts_svg.append(
                f'<line x1="{kx:.1f}" y1="{bar_y:.1f}" x2="{kx:.1f}" y2="{bar_y + bar_h:.1f}" '
                f'stroke="#1f2933" stroke-width="1.2"/>'
            )
            cursor += kerf_mm

    rem = float(board.get("left_mm", 0.0))
    if rem > 1.0:
        rx = pad_x + cursor * scale
        rw = max(pad_x + inner_w - rx, 0.0)
        if rw > 42:
            parts_svg.append(
                f'<text x="{rx + rw / 2:.1f}" y="{bar_y + bar_h / 2 + 4:.1f}" text-anchor="middle" '
                f'font-size="10.5" fill="#616e7c">остаток {rem:g} мм</text>'
            )

    parts_svg.append("</svg>")
    return "\n".join(parts_svg)


def sheet_cut_svg(sheet: dict, kerf_mm: float, trim_mm: float, *, sku_map=None) -> str:
    """SVG-схема гильотинного 2D-раскроя листа с цветами SKU, текстурой и остатками."""
    W = 760.0
    pad_x = 20.0
    header_h = 26.0
    L = max(float(sheet["length_mm"]), 1.0)
    B = max(float(sheet["width_mm"]), 1.0)
    draw_w = W - 2 * pad_x
    scale = min(draw_w / L, 300.0 / B)
    box_w = L * scale
    box_h = B * scale
    H = header_h + box_h + 26.0

    grain_txt = "текстура вдоль длины →" if sheet.get("grain_axis") == "length" else "без направленной текстуры"
    parts_svg: list[str] = [
        f'<svg class="cut-svg" viewBox="0 0 {W:.0f} {H:.0f}" '
        f'role="img" aria-label="Раскрой листа {escape(str(sheet["id"]))}">',
        f'<text x="{pad_x:.1f}" y="17" font-size="12" font-weight="600" fill="#222a33">'
        f'Лист {escape(str(sheet["id"]))} ({escape(str(sheet["source"]))}) — '
        f'{L:g} × {B:g} × {float(sheet["thickness_mm"]):g} мм · '
        f'использование {float(sheet.get("utilization_pct", 0.0)):.1f} % · {grain_txt}</text>',
        f'<rect x="{pad_x:.1f}" y="{header_h:.1f}" width="{box_w:.1f}" height="{box_h:.1f}" '
        f'rx="3" fill="#f1f5f9" stroke="#64748b" stroke-width="1.3"/>',
    ]

    if trim_mm > 0:
        tpx = trim_mm * scale
        parts_svg.append(
            f'<rect x="{pad_x + tpx:.1f}" y="{header_h + tpx:.1f}" '
            f'width="{max(box_w - 2 * tpx, 0):.1f}" height="{max(box_h - 2 * tpx, 0):.1f}" '
            f'fill="none" stroke="#94a3b8" stroke-dasharray="4 3" stroke-width="0.9"/>'
        )

    for cut in sheet.get("cuts", []):
        name = str(cut["name"])
        color = sku_map.color_of(name) if sku_map is not None else "#E18732"
        code = sku_map.code_of(name) if sku_map is not None else ""
        fg = _text_color_for_bg(color)
        x = pad_x + float(cut["x_mm"]) * scale
        y = header_h + float(cut["y_mm"]) * scale
        w = max(float(cut["length_mm"]) * scale, 2.0)
        h = max(float(cut["width_mm"]) * scale, 2.0)
        parts_svg.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" '
            f'rx="2" fill="{escape(color)}" stroke="#1e293b" stroke-width="1"/>'
        )
        badge = f"[{code}] " if code else ""
        if w > 54 and h > 26:
            parts_svg.append(
                f'<text x="{x + w / 2:.1f}" y="{y + h / 2 - 2:.1f}" text-anchor="middle" '
                f'font-size="11" font-weight="700" fill="{fg}">{escape(badge + name)}</text>'
            )
            parts_svg.append(
                f'<text x="{x + w / 2:.1f}" y="{y + h / 2 + 12:.1f}" text-anchor="middle" '
                f'font-size="10" fill="{fg}">{float(cut["length_mm"]):g} × {float(cut["width_mm"]):g} мм</text>'
            )
        elif w > 24 and h > 14:
            parts_svg.append(
                f'<text x="{x + w / 2:.1f}" y="{y + h / 2 + 4:.1f}" text-anchor="middle" '
                f'font-size="10" font-weight="700" fill="{fg}">{escape(code or name[:4])}</text>'
            )

    offcuts_txt = ", ".join(
        f"{o['length_mm']:g}×{o['width_mm']:g} мм" for o in sheet.get("offcuts", [])
    )
    parts_svg.append(
        f'<text x="{pad_x:.1f}" y="{H - 6:.1f}" font-size="10.5" fill="#52606d">'
        f'Пропил {kerf_mm:g} мм, обрезка кромок {trim_mm:g} мм'
        + (f' · деловые остатки: {offcuts_txt}' if offcuts_txt else "")
        + "</text>"
    )
    parts_svg.append("</svg>")
    return "\n".join(parts_svg)
