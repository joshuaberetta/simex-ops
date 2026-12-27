"""A Word document (.docx) from Markdown, for the Assistant's documents (ops/assistant.py). Written by
hand, no dependency: headings, paragraphs, bold / italic / code, bullet and numbered lists, block
quotes, tables, rules. Links keep their text and address."""

import io
import re
import zipfile
from xml.sax.saxutils import escape

CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
</Types>"""
RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
</Relationships>"""
DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""


def _style(sid, name, size, bold=False, colour="", before=0, after=120, based="Normal"):
    rpr = f'<w:sz w:val="{size}"/>' + ("<w:b/>" if bold else "") + (f'<w:color w:val="{colour}"/>' if colour else "")
    return (f'<w:style w:type="paragraph" w:styleId="{sid}"><w:name w:val="{name}"/><w:basedOn w:val="{based}"/>'
            f'<w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="{before}" w:after="{after}"/>'
            f'</w:pPr><w:rPr>{rpr}</w:rPr></w:style>')


STYLES = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles {W}>'
          '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>'
          '<w:sz w:val="22"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="264" '
          'w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
          '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>'
          + _style("Title", "Title", 40, True, "1F3864", 0, 240)
          + _style("Heading1", "heading 1", 32, True, "1F3864", 360, 120)
          + _style("Heading2", "heading 2", 26, True, "2E5395", 240, 80)
          + _style("Heading3", "heading 3", 23, True, "2E5395", 200, 60)
          + '<w:style w:type="paragraph" w:styleId="Quote"><w:name w:val="Quote"/><w:basedOn w:val="Normal"/>'
            '<w:pPr><w:ind w:left="567"/></w:pPr><w:rPr><w:i/><w:color w:val="555555"/></w:rPr></w:style>'
          + '<w:style w:type="table" w:styleId="Grid"><w:name w:val="Table Grid"/><w:tblPr><w:tblBorders>'
          + "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
                    for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
          + '</w:tblBorders><w:tblCellMar><w:left w:w="80" w:type="dxa"/><w:right w:w="80" w:type="dxa"/>'
            '</w:tblCellMar></w:tblPr></w:style></w:styles>')

# _emphasis_ only between words' edges: needs_assessment_v2.xlsx and an address keep their underscores.
INLINE = re.compile(r"(\*\*[^*]+\*\*|(?<!\w)__[^_]+__(?!\w)|\*[^*\s][^*]*\*|(?<!\w)_[^_\s][^_]*_(?!\w)|`[^`]+`"
                    r"|\[[^\]]+\]\([^)\s]+\))")
CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")  # not allowed in XML: Word refuses the file


def _t(text):
    return f'<w:t xml:space="preserve">{escape(CONTROL.sub(" ", text))}</w:t>'


def runs(text, bold=False):
    """Inline Markdown as Word runs."""
    out = []
    for piece in INLINE.split(text or ""):
        if not piece:
            continue
        rpr, t = "<w:b/>" if bold else "", piece
        if piece.startswith(("**", "__")) and len(piece) > 4 and piece.endswith(piece[:2]):
            rpr, t = "<w:b/>", piece[2:-2]
        elif piece[0] in "*_" and piece.endswith(piece[0]) and len(piece) > 2:
            rpr, t = rpr + "<w:i/>", piece[1:-1]
        elif piece.startswith("`") and piece.endswith("`"):
            rpr, t = rpr + '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas"/>', piece[1:-1]
        elif piece.startswith("[") and "](" in piece:
            label, url = piece[1:-1].split("](", 1)
            out.append(f"<w:r><w:rPr>{rpr}<w:u w:val=\"single\"/><w:color w:val=\"1F5FAD\"/></w:rPr>{_t(label)}</w:r>")
            if url.startswith("http") and url != label:
                out.append(f"<w:r><w:rPr>{rpr}<w:color w:val=\"777777\"/></w:rPr>{_t(f' ({url})')}</w:r>")
            continue
        out.append(f"<w:r>{f'<w:rPr>{rpr}</w:rPr>' if rpr else ''}{_t(t)}</w:r>")
    return "".join(out)


def para(text, style="", indent=0, prefix=""):
    ppr = (f'<w:pStyle w:val="{style}"/>' if style else "") + (
        f'<w:ind w:left="{indent}" w:hanging="283"/>' if indent else "")
    return f"<w:p>{f'<w:pPr>{ppr}</w:pPr>' if ppr else ''}{_t_run(prefix)}{runs(text)}</w:p>"


def _t_run(prefix):
    return f"<w:r>{_t(prefix)}</w:r>" if prefix else ""


def _cells(line):
    line = line.strip().strip("|")
    return [c.strip() for c in line.split("|")]


def table(rows):
    head, body = rows[0], rows[1:]
    n = max(len(r) for r in rows)
    out = ['<w:tbl><w:tblPr><w:tblStyle w:val="Grid"/><w:tblW w:w="5000" w:type="pct"/></w:tblPr><w:tblGrid>'
           + "".join("<w:gridCol/>" for _ in range(n)) + "</w:tblGrid>"]
    for i, r in enumerate([head] + body):
        cells = (r + [""] * n)[:n]
        shade = '<w:shd w:val="clear" w:color="auto" w:fill="E7EEF7"/>' if i == 0 else ""
        out.append("<w:tr>" + "".join(f"<w:tc><w:tcPr>{shade}</w:tcPr><w:p>{runs(c, bold=i == 0)}</w:p></w:tc>"
                                      for c in cells) + "</w:tr>")
    out.append("</w:tbl><w:p/>")
    return "".join(out)


def body_xml(md, title=""):
    lines = (md or "").replace("\r\n", "\n").split("\n")
    out, i = [], 0
    if title and not (lines and re.match(r"#\s", lines[0].strip())):
        out.append(para(title, "Title"))
    while i < len(lines):
        raw = lines[i]
        line = raw.strip()
        if not line:
            i += 1
            continue
        if line.startswith("```"):
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                out.append(f'<w:p><w:r><w:rPr><w:rFonts w:ascii="Consolas" w:hAnsi="Consolas"/><w:sz w:val="20"/>'
                           f'</w:rPr>{_t(lines[i])}</w:r></w:p>')
                i += 1
            i += 1
            continue
        m = re.match(r"(#{1,6})\s+(.*)", line)
        if m:
            level = len(m.group(1))
            style = "Title" if level == 1 and not out else f"Heading{min(3, level)}"
            out.append(para(m.group(2).strip("# "), style))
            i += 1
            continue
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", line):
            out.append('<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="999999"/>'
                       '</w:pBdr></w:pPr></w:p>')
            i += 1
            continue
        if line.startswith("|") and i + 1 < len(lines) and re.match(r"^\|?\s*:?-{2,}", lines[i + 1].strip()):
            rows = [_cells(line)]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(_cells(lines[i]))
                i += 1
            out.append(table(rows))
            continue
        m = re.match(r"^(\s*)([-*+]|\d+[.)])\s+(.*)", raw)
        if m:
            depth = len(m.group(1).replace("\t", "  ")) // 2
            mark = "•" if m.group(2) in "-*+" else m.group(2)
            text = re.sub(r"^\[( |x|X)\]\s+", lambda x: "☐ " if x.group(1) == " " else "☑ ", m.group(3))
            out.append(para(text, indent=567 + 360 * depth, prefix=mark + "\t"))
            i += 1
            continue
        if line.startswith(">"):
            out.append(para(line.lstrip("> "), "Quote"))
            i += 1
            continue
        buf = [line]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^\s*(#|```|>|\||[-*+]\s|\d+[.)]\s)", lines[i]):
            buf.append(lines[i].strip())
            i += 1
        out.append(para(" ".join(buf)))
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {W}><w:body>{"".join(out)}' \
           '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" ' \
           'w:left="1134" w:header="567" w:footer="567" w:gutter="0"/></w:sectPr></w:body></w:document>'


def build(md, title="", creator="SimexOS Assistant"):
    """The .docx file's bytes. creator is what the file's properties name as its author: the
    Assistant's own documents keep the default (assistant_use.made_document reads it)."""
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties '
            'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>' + escape(CONTROL.sub(" ", title or "")) + '</dc:title>'
            '<dc:creator>' + escape(CONTROL.sub(" ", creator or "")) + '</dc:creator></cp:coreProperties>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/_rels/document.xml.rels", DOC_RELS)
        z.writestr("word/document.xml", body_xml(md, title))
        z.writestr("word/styles.xml", STYLES)
        z.writestr("docProps/core.xml", core)
    return buf.getvalue()


def filename(title, ext="docx"):
    name = re.sub(r"[^\w\s.-]", "", title or "Document").strip()[:80] or "Document"
    return f"{name}.{ext}"
