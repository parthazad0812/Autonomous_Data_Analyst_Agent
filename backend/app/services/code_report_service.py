"""
Code Improvement Report — renders the structured report document to a professional PDF
with ReportLab, plus matplotlib charts drawn only from measured data.

Reuses the page-numbering canvas of the existing analysis report service (imported,
not modified), so the analysis PDF is unaffected.
"""

from __future__ import annotations

import io
import re

from app.services.report_service import _make_page_number_canvas

# ── Chart styling (reference palette: one hue for magnitude, fixed status colours) ──
SURFACE = "#fcfcfb"
TEXT_PRIMARY = "#0b0b0b"
TEXT_SECONDARY = "#52514e"
GRID = "#e4e3df"
SERIES = "#2a78d6"
STATUS_COLORS = {"passed": "#0ca30c", "failed": "#d03b3b", "environment_blocked": "#ec835a",
                 "unvalidated": "#9a9893"}
STATUS_LABELS = {"passed": "Passed", "failed": "Failed", "environment_blocked": "Environment-blocked",
                 "unvalidated": "Unvalidated"}


def _style_axes(ax):
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=TEXT_SECONDARY, labelsize=8, length=0)
    ax.yaxis.grid(True, color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)


def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=160, bbox_inches="tight", facecolor=SURFACE)
    import matplotlib.pyplot as plt
    plt.close(fig)
    return buf.getvalue()


def render_chart(chart_id: str, spec: dict) -> bytes | None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    if spec.get("type") == "small_multiples":
        series = spec["series"][:8]
        cols = min(4, len(series))
        rows = (len(series) + cols - 1) // cols
        fig, axes = plt.subplots(rows, cols, figsize=(2.6 * cols, 2.3 * rows), squeeze=False, facecolor=SURFACE)
        for ax in axes.flat[len(series):]:
            ax.set_visible(False)
        for ax, s in zip(axes.flat, series):
            labels = list(s["values"])
            vals = [s["values"][k] for k in labels]
            short = [l.replace("Iteration ", "It ") for l in labels]
            bars = ax.bar(short, vals, color=SERIES, width=0.55, edgecolor=SURFACE, linewidth=2)
            _style_axes(ax)
            ax.set_title(s["metric"] + (f" ({s['unit']})" if s.get("unit") and s["unit"] not in
                                        ("lines", "issues", "errors", "tests") else ""),
                         fontsize=9, color=TEXT_PRIMARY, loc="left")
            for b, v in zip(bars, vals):
                ax.annotate(f"{v:g}", (b.get_x() + b.get_width() / 2, b.get_height()), ha="center",
                            va="bottom", fontsize=7, color=TEXT_SECONDARY, xytext=(0, 2), textcoords="offset points")
            ax.margins(y=0.18)
        fig.tight_layout()
        return _png(fig)

    if spec.get("type") == "stacked_bar":
        rows = spec["rows"]
        labels = [r["iteration"] for r in rows]
        fig, ax = plt.subplots(figsize=(6.4, 2.8), facecolor=SURFACE)
        bottom = [0] * len(rows)
        for key in ("passed", "failed", "environment_blocked", "unvalidated"):
            vals = [r.get(key, 0) for r in rows]
            if not any(vals):
                continue
            ax.bar(labels, vals, bottom=bottom, color=STATUS_COLORS[key], label=STATUS_LABELS[key],
                   width=0.5, edgecolor=SURFACE, linewidth=2)
            bottom = [b + v for b, v in zip(bottom, vals)]
        _style_axes(ax)
        ax.set_ylabel("Execution attempts", fontsize=8, color=TEXT_SECONDARY)
        ax.set_ylim(0, 3.4)
        ax.set_yticks([0, 1, 2, 3])
        ax.legend(fontsize=8, frameon=False, loc="upper left", bbox_to_anchor=(1.0, 1.0), labelcolor=TEXT_PRIMARY)
        fig.tight_layout()
        return _png(fig)

    if spec.get("type") == "hbar":
        rows = spec["rows"][::-1]
        fig, ax = plt.subplots(figsize=(6.4, 0.45 * len(rows) + 1.0), facecolor=SURFACE)
        bars = ax.barh([r["label"] for r in rows], [r["value"] for r in rows], color=SERIES, height=0.5,
                       edgecolor=SURFACE, linewidth=2)
        _style_axes(ax)
        ax.yaxis.grid(False)
        ax.xaxis.grid(True, color=GRID, linewidth=0.6)
        ax.set_xlabel("Occurrences", fontsize=8, color=TEXT_SECONDARY)
        for b in bars:
            ax.annotate(f"{int(b.get_width())}", (b.get_width(), b.get_y() + b.get_height() / 2), va="center",
                        fontsize=8, color=TEXT_SECONDARY, xytext=(3, 0), textcoords="offset points")
        ax.margins(x=0.12)
        fig.tight_layout()
        return _png(fig)
    return None


# ── PDF ───────────────────────────────────────────────────────────────────────

def _esc(text) -> str:
    return str(text if text is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _inline(text) -> str:
    t = _esc(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"`([^`]+?)`", r'<font name="Courier" size="8">\1</font>', t)
    return t


def build_code_report_pdf(document: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import (HRFlowable, Image, KeepTogether, PageBreak, Paragraph, Preformatted,
                                    SimpleDocTemplate, Spacer, Table, TableStyle)

    INDIGO, DARK, BODY, MUTED = (colors.HexColor(c) for c in ("#4f46e5", "#111827", "#374151", "#6b7280"))
    BORDER, BG_CODE, BG_HEAD = (colors.HexColor(c) for c in ("#e5e7eb", "#f3f4f6", "#eef2ff"))
    STATUS_BG = {
        "validated": ("#dcfce7", "#166534"), "passed": ("#dcfce7", "#166534"),
        "partially_validated": ("#fef3c7", "#92400e"), "environment_blocked": ("#fef3c7", "#92400e"),
        "failed_validation": ("#fee2e2", "#991b1b"), "failed": ("#fee2e2", "#991b1b"),
        "execution_unavailable": ("#f3f4f6", "#374151"), "unvalidated": ("#f3f4f6", "#374151"),
    }

    def ps(name, **kw):
        return ParagraphStyle(name, **kw)

    s_title = ps("CTitle", fontName="Helvetica-Bold", fontSize=20, leading=25, textColor=DARK, spaceAfter=4)
    s_meta = ps("CMeta", fontName="Helvetica", fontSize=8.5, leading=12, textColor=MUTED)
    s_h1 = ps("CH1", fontName="Helvetica-Bold", fontSize=15, leading=20, textColor=DARK, spaceBefore=16, spaceAfter=8)
    s_h2 = ps("CH2", fontName="Helvetica-Bold", fontSize=11, leading=15, textColor=INDIGO, spaceBefore=10, spaceAfter=4)
    s_body = ps("CBody", fontName="Helvetica", fontSize=9.5, leading=14, textColor=BODY, spaceAfter=6)
    s_bullet = ps("CBullet", parent=s_body, leftIndent=14, bulletIndent=4, spaceAfter=3)
    s_note = ps("CNote", fontName="Helvetica-Oblique", fontSize=8.5, leading=12, textColor=MUTED, leftIndent=8,
                borderPadding=6, backColor=colors.HexColor("#f9fafb"), spaceAfter=8, spaceBefore=2)
    s_cell = ps("CCell", fontName="Helvetica", fontSize=7.8, leading=10, textColor=BODY)
    s_cell_head = ps("CCellHead", fontName="Helvetica-Bold", fontSize=7.8, leading=10, textColor=DARK)
    s_caption = ps("CCaption", fontName="Helvetica-Oblique", fontSize=8, leading=11, textColor=MUTED,
                   spaceAfter=3, spaceBefore=4)
    s_code = ps("CCode", fontName="Courier", fontSize=6.8, leading=8.4, textColor=DARK)
    s_footer = ps("CFooter", fontName="Helvetica", fontSize=8, textColor=MUTED, alignment=TA_CENTER)

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=1.8 * cm,
                            bottomMargin=1.8 * cm, title=document.get("title", "Code Improvement Report"),
                            author="Autonomous Data Analyst Agent — Code Improvement Studio")
    W = A4[0] - 4 * cm
    story: list = []
    charts = document.get("charts") or {}

    def status_badge(label: str, value: str):
        bg, fg = STATUS_BG.get(value, ("#f3f4f6", "#374151"))
        t = Table([[Paragraph(f'<font color="{fg}"><b>{_esc(label)}:</b> {_esc(str(value).replace("_", " ").upper())}</font>',
                              s_body)]], colWidths=[W])
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(bg)),
                               ("LEFTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 6),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 2), ("ROUNDEDCORNERS", [4])]))
        return t

    def data_table(block):
        cols = block["columns"]
        rows = block["rows"]
        if not rows:
            return None
        n = len(cols)
        if n == 2 and not cols[0]:
            widths = [W * 0.22, W * 0.78]
        else:
            # Natural width per column (≈4.3pt per char at 7.8pt + padding). Short columns keep their natural
            # width so words never wrap mid-word; the remaining width goes to long text columns.
            longest_word = [max([len(w) for w in str(c).split()] + [len(w) for r in rows if i < len(r)
                                 for w in str(r[i]).split()] + [3]) for i, c in enumerate(cols)]
            natural = [min(max([len(str(c))] + [len(str(r[i])) for r in rows if i < len(r)]), 140) * 4.3 + 10
                       for i, c in enumerate(cols)]
            minimum = [min(w * 4.6 + 10, W * 0.3) for w in longest_word]
            if sum(natural) <= W:
                widths = [nw * W / sum(natural) for nw in natural]
            else:
                short = [i for i in range(n) if natural[i] <= W * 0.16]
                fixed = sum(max(natural[i], minimum[i]) for i in short)
                long_total = sum(natural[i] for i in range(n) if i not in short) or 1
                widths = [max(natural[i], minimum[i]) if i in short
                          else max(minimum[i], (W - fixed) * natural[i] / long_total) for i in range(n)]
                scale = W / sum(widths)
                widths = [w * scale for w in widths]
        data = []
        if any(cols):
            data.append([Paragraph(_esc(c), s_cell_head) for c in cols])
        for r in rows:
            data.append([Paragraph(_inline(str(c)[:1500]), s_cell) for c in r] + [Paragraph("", s_cell)] * (n - len(r)))
        t = Table(data, colWidths=widths, repeatRows=1 if any(cols) else 0)
        style = [("GRID", (0, 0), (-1, -1), 0.4, BORDER), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                 ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                 ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
        if any(cols):
            style.append(("BACKGROUND", (0, 0), (-1, 0), BG_HEAD))
        else:
            style.append(("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f9fafb")))
        t.setStyle(TableStyle(style))
        return t

    def code_block(code: str):
        lines = []
        for line in (code or "").split("\n"):
            while len(line) > 105:
                lines.append(line[:105])
                line = "  -> " + line[105:]
            lines.append(line)
        flow = []
        chunk = 70  # split long listings so they can break across pages
        for i in range(0, max(len(lines), 1), chunk):
            p = Preformatted("\n".join(lines[i:i + chunk]), s_code)
            t = Table([[p]], colWidths=[W])
            t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), BG_CODE), ("LEFTPADDING", (0, 0), (-1, -1), 6),
                                   ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
            flow.append(t)
        return flow

    # ── Cover header ──────────────────────────────────────────────────────────
    meta = document.get("meta", {})
    header = Table([[Paragraph(_esc(document.get("title")), s_title)]], colWidths=[W])
    header.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f5f3ff")),
                                ("LINEBELOW", (0, 0), (-1, -1), 2, INDIGO),
                                ("LEFTPADDING", (0, 0), (-1, -1), 14), ("TOPPADDING", (0, 0), (-1, -1), 12),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 12)]))
    story += [header, Spacer(1, 6), Paragraph(
        f"<b>File:</b> {_esc(meta.get('filename'))} &nbsp; <b>Language:</b> {_esc(meta.get('language'))} &nbsp; "
        f"<b>Domain:</b> {_esc(meta.get('domain'))} &nbsp; <b>Iterations:</b> {_esc(meta.get('iterations'))} &nbsp; "
        f"<b>Execution attempts:</b> {_esc(meta.get('attempts'))} &nbsp; <b>Generated:</b> {_esc(meta.get('generated_at'))}",
        s_meta), Spacer(1, 8), status_badge("Final validation status", meta.get("final_status", "")), Spacer(1, 8)]

    # ── Contents ──────────────────────────────────────────────────────────────
    toc = [[Paragraph(f"{s['number']}." if s.get("number") else "", s_cell), Paragraph(_esc(s["title"]), s_cell)]
           for s in document.get("sections", [])]
    t = Table(toc, colWidths=[1.0 * cm, W - 1.0 * cm])
    t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.3, BORDER), ("TOPPADDING", (0, 0), (-1, -1), 2),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    story += [Paragraph("Contents", s_h2), t, HRFlowable(width=W, thickness=1, color=BORDER, spaceBefore=10, spaceAfter=4)]

    # ── Sections ──────────────────────────────────────────────────────────────
    for section in document.get("sections", []):
        if section["id"].startswith("appendix") or section["id"] == "comparative_analysis":
            story.append(PageBreak())
        title = f"{section['number']}. {section['title']}" if section.get("number") else section["title"]
        story.append(Paragraph(_esc(title), s_h1))
        for b in section["blocks"]:
            t = b["type"]
            if t == "paragraph" and b.get("text"):
                for para in str(b["text"]).split("\n\n"):
                    story.append(Paragraph(_inline(para).replace("\n", "<br/>"), s_body))
            elif t == "subheading":
                story.append(Paragraph(_esc(b["text"]), s_h2))
            elif t == "bullets":
                for item in b["items"]:
                    story.append(Paragraph(_inline(item), s_bullet, bulletText="•"))
            elif t == "note":
                story.append(Paragraph(_inline(b["text"]), s_note))
            elif t == "status":
                story += [status_badge(b["label"], b["status"]), Spacer(1, 6)]
            elif t == "table":
                tbl = data_table(b)
                if tbl is not None:
                    caption = [Paragraph(_esc(b["caption"]), s_caption)] if b.get("caption") else []
                    if len(b["rows"]) <= 8:
                        story.append(KeepTogether(caption + [tbl]))   # never orphan a caption or a short table
                    else:
                        story += caption + [tbl]                       # long tables split; header row repeats
                    story.append(Spacer(1, 8))
            elif t == "code":
                story += code_block(b["code"]) + [Spacer(1, 6)]
            elif t == "chart":
                spec = charts.get(b["chart"])
                if not spec:
                    continue
                try:
                    png = render_chart(b["chart"], spec)
                except Exception:
                    png = None
                if png:
                    from reportlab.lib.utils import ImageReader
                    iw, ih = ImageReader(io.BytesIO(png)).getSize()
                    width = min(W, iw * 0.45)
                    img = Image(io.BytesIO(png), width=width, height=width * ih / iw)
                    story.append(KeepTogether([img, Paragraph(_esc(b.get("caption", "")), s_caption)]))

    story += [Spacer(1, 16), HRFlowable(width=W, thickness=1, color=BORDER, spaceAfter=6),
              Paragraph("Generated by the <b>Code Improvement Studio</b> — Autonomous Data Analyst Agent. "
                        "All metrics are measured; 'unavailable' marks values that could not be measured.", s_footer)]
    doc.build(story, canvasmaker=_make_page_number_canvas(Canvas))
    return buffer.getvalue()
