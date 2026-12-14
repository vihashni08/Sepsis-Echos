"""Turn an SBAR report into a one-page PDF a doctor can print or attach to notes."""
from __future__ import annotations

import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def report_pdf(r: dict) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=12 * mm, bottomMargin=12 * mm)
    st = getSampleStyleSheet()
    small = st["BodyText"].clone("small", fontSize=8.5, leading=11)
    h = st["Heading3"]
    s, b, a = r["situation"], r["background"], r["assessment"]
    out = [Paragraph(f"SBAR decision report: {r['bed']} (patient {r['patient']}), ward hour {r['ward_hour']}", st["Heading2"]),
           Paragraph(f"<b>{r['headline']}</b>", st["BodyText"]), Spacer(1, 4)]

    out.append(Paragraph("S: Situation", h))
    risk = f"{s['risk']:.1%} (alert line {s['alert_line']:.1%})" if s["risk"] is not None else "not yet assessed"
    out.append(Paragraph(f"Sepsis risk in the next 6 hours: {risk}. NEWS2 {s['news2']}: {s['band']['band']}. "
                         f"Red-zone vitals: {', '.join(s['red_flags']) or 'none'}.", small))

    out.append(Paragraph("B: Background", h))
    trend = "; ".join(f"{k} {v:+.1f}" for k, v in b["vital_change_6h"].items() if v is not None)
    out.append(Paragraph(f"Age {b['age']:.0f}, {b['sex']}, {b['hours_in_icu']} h in ICU. Change over 6 h: {trend or 'n/a'}. "
                         f"Risk trend {'rising against own past' if b['rising'] else 'not rising'}.", small))

    out.append(Paragraph("A: Assessment", h))
    rows = [["Measurement", "Value", "Normal", "Status", "NEWS2", "Measured"]] + [
        [m["name"], f"{m['value']} {m['unit']}", m["normal"], m["status"],
         "" if m["news2_points"] is None else str(m["news2_points"]), f"{m['hours_ago']} h ago"] for m in a["measurements"]]
    t = Table(rows, repeatRows=1, colWidths=[42 * mm, 30 * mm, 26 * mm, 26 * mm, 16 * mm, 24 * mm])
    style = [("FONT", (0, 0), (-1, -1), "Helvetica", 8), ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8),
             ("GRID", (0, 0), (-1, -1), 0.25, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke)]
    for i, m in enumerate(a["measurements"], 1):
        if m["status"] in ("low", "high"):
            style.append(("TEXTCOLOR", (3, i), (3, i), colors.red))
    t.setStyle(TableStyle(style))
    out += [t, Spacer(1, 4)]
    sofa = ", ".join(f"{k} {v}" for k, v in a["sofa"]["parts"].items()) or "no labs yet"
    out.append(Paragraph(f"qSOFA {a['qsofa']} {a['qsofa_note']}. Partial SOFA {a['sofa']['total']} ({sofa}); "
                         f"{a['sofa']['missing']}.", small))
    if a["why"]:
        out.append(Paragraph("<b>Why the model gives this risk (SHAP):</b> " + " ".join(f["text"] for f in a["why"]), small))
    if a["what_if"]:
        out.append(Paragraph("<b>What would bring it under the line:</b> " + " ".join(a["what_if"]), small))
    if a["gaps"]:
        out.append(Paragraph("<b>Missing or out-of-date tests:</b> " + " ".join(a["gaps"]), small))

    out.append(Paragraph("R: Recommendation", h))
    for rec in r["recommendations"]:
        out.append(Paragraph(f"[{rec['priority']}] {rec['text']} <i>({rec['source']})</i>", small))
    dec = r.get("decision")
    if dec:
        out.append(Paragraph(f"<b>Clinician decision:</b> {'accepted' if dec['agree'] else 'overridden'}. {dec.get('note', '')}", small))
    out += [Spacer(1, 6), Paragraph(r["disclaimer"], small), Paragraph("Sources: " + "; ".join(r["sources"]), small)]
    doc.build(out)
    return buf.getvalue()
