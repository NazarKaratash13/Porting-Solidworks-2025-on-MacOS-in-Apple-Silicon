"""Read and change the cells of an Excel workbook (.xlsx, .xlsm) with the standard library.

Only what a design table needs. Everything else in the workbook stays as it is: a change rewrites the
worksheet with its formatting, formulas and other sheets intact, and cells that hold a formula are never
overwritten.
"""
import io
import os
from pathlib import Path
import posixpath
import re
import tempfile
from xml.dom import minidom
from xml.sax.saxutils import escape, quoteattr
import zipfile

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RELATIONS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MAXIMUM_PART = 64 * 1024 * 1024  # of one XML part, unpacked


def column_letters(column):
    letters = ""
    while column:
        column, rest = divmod(column - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def reference(row, column):
    return f"{column_letters(column)}{row}"


def position(cell):
    """(row, column) of a reference such as B12 or $B$12."""
    match = re.fullmatch(r"\$?([A-Z]{1,3})\$?(\d{1,7})", cell.upper())
    if not match:
        raise ValueError(f"not a cell: {cell!r}")
    column = 0
    for letter in match[1]:
        column = column * 26 + ord(letter) - 64
    return int(match[2]), column


def plain_number(value):
    """A number as a user types it: 10, not 10.0; 0.1, not 0.1000000001."""
    value = float(value)
    return str(int(value)) if value == int(value) and abs(value) < 1e15 else format(value, ".12g")


def children(node, name):
    return [item for item in node.childNodes if item.nodeType == item.ELEMENT_NODE and item.localName == name]


def text_of(node):
    """The text of a string item: its own t elements and those of its runs, not phonetic guides."""
    parts = children(node, "t") + [t for run in children(node, "r") for t in children(run, "t")]
    return "".join(child.data for part in parts for child in part.childNodes
                   if child.nodeType in (child.TEXT_NODE, child.CDATA_SECTION_NODE))


class Sheet:
    def __init__(self, name, part, document, shared):
        self.name, self.part, self.document = name, part, document
        self.cells, self.formulas, self.hidden_rows = {}, set(), set()
        self.changed = False
        self.prefix = document.documentElement.prefix
        self.data = children(document.documentElement, "sheetData")[0]
        self.rows = {}
        last = 0
        for row in children(self.data, "row"):
            last = int(row.getAttribute("r") or last + 1)
            self.rows[last] = row
            column = 0
            for cell in children(row, "c"):
                where = cell.getAttribute("r")
                column = position(where)[1] if where else column + 1
                value = self.value(cell, shared)
                if children(cell, "f"):
                    self.formulas.add((last, column))
                if value is not None and value != "":
                    self.cells[last, column] = value

    @staticmethod
    def value(cell, shared):
        kind = cell.getAttribute("t") or "n"
        if kind == "inlineStr":
            items = children(cell, "is")
            return text_of(items[0]) if items else None
        items = children(cell, "v")
        raw = "".join(child.data for child in items[0].childNodes) if items else ""
        if not raw:
            return None
        if kind == "s":
            return shared[int(raw)]
        if kind == "b":
            return raw == "1"
        if kind in ("str", "e", "d"):
            return raw
        return float(raw)

    def element(self, name):
        return self.document.createElementNS(MAIN, f"{self.prefix}:{name}" if self.prefix else name)

    def row(self, number):
        row = self.rows.get(number)
        if row is None:
            row = self.element("row")
            row.setAttribute("r", str(number))
            following = [other for other in self.rows if other > number]
            self.data.insertBefore(row, self.rows[min(following)] if following else None)
            self.rows[number] = row
        return row

    def cell(self, row, column, beside=False):
        """The cell's element; a new one looks like the one above it, or like the one `beside` it."""
        element, following = self.row(row), None
        for cell in children(element, "c"):
            where = position(cell.getAttribute("r"))[1] if cell.getAttribute("r") else None
            if where is None:
                raise ValueError("cells without references")
            if where == column:
                return cell
            if where > column:
                following = cell
                break
        cell = self.element("c")
        cell.setAttribute("r", reference(row, column))
        above, left = (row - 1, column), (row, column - 1)
        for near in (left, above) if beside else (above, left):
            style = self.style(*near)
            if style:
                cell.setAttribute("s", style)
                break
        element.insertBefore(cell, following)
        if element.hasAttribute("spans"):
            element.removeAttribute("spans")
        return cell

    def style(self, row, column):
        for cell in children(self.rows[row], "c") if row in self.rows else ():
            if cell.getAttribute("r") == reference(row, column):
                return cell.getAttribute("s")
        return ""

    def set(self, row, column, value, beside=False):
        """Set a cell to a number, a text or None; False when it holds a formula."""
        if (row, column) in self.formulas:
            return False
        cell = self.cell(row, column, beside)
        while cell.firstChild:
            cell.removeChild(cell.firstChild)
        if cell.hasAttribute("t"):
            cell.removeAttribute("t")
        if value is None or value == "":
            self.cells.pop((row, column), None)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            item = self.element("v")
            item.appendChild(self.document.createTextNode(repr(float(value)).removesuffix(".0")))
            cell.appendChild(item)
            self.cells[row, column] = float(value)
        else:
            cell.setAttribute("t", "inlineStr")
            outer, inner = self.element("is"), self.element("t")
            inner.setAttribute("xml:space", "preserve")
            inner.appendChild(self.document.createTextNode(str(value)))
            outer.appendChild(inner)
            cell.appendChild(outer)
            self.cells[row, column] = str(value)
        dimension = children(self.document.documentElement, "dimension")
        if dimension:  # only a hint, and now perhaps wrong
            self.document.documentElement.removeChild(dimension[0])
        self.changed = True
        return True


class Workbook:
    """`names` holds the defined names that point at one cell: {name: (sheet name, row, column)}."""

    def __init__(self, data):
        self.archive = zipfile.ZipFile(io.BytesIO(data))
        self.parts = {name.lower(): name for name in self.archive.namelist()}
        self.sheets, self.names = [], {}
        book = self.xml("xl/workbook.xml").documentElement
        targets = {}
        for item in self.xml("xl/_rels/workbook.xml.rels").documentElement.childNodes:
            if item.nodeType == item.ELEMENT_NODE:
                targets[item.getAttribute("Id")] = posixpath.normpath(
                    posixpath.join("/xl", item.getAttribute("Target"))).lstrip("/")
        shared = []
        if "xl/sharedstrings.xml" in self.parts:
            shared = [text_of(item) for item in children(self.xml("xl/sharedStrings.xml").documentElement, "si")]
        for group in children(book, "sheets"):
            for item in children(group, "sheet"):
                part = targets.get(item.getAttributeNS(RELATIONS, "id"), "")
                if part.startswith("xl/worksheets/") and part.lower() in self.parts:
                    self.sheets.append(Sheet(item.getAttribute("name"), part, self.xml(part), shared))
        for group in children(book, "definedNames"):
            for item in children(group, "definedName"):
                target = "".join(child.data for child in item.childNodes if child.nodeType == child.TEXT_NODE)
                match = re.fullmatch(r"(?:'((?:[^']|'')+)'|([^'!]+))!(\$?[A-Z]{1,3}\$?\d{1,7})", target)
                if match:
                    sheet = match[1].replace("''", "'") if match[1] else match[2]
                    self.names[item.getAttribute("name")] = (sheet, *position(match[3]))
        if not self.sheets:
            raise ValueError("the workbook has no worksheet")

    @classmethod
    def read(cls, path):
        return cls(Path(path).read_bytes())

    def xml(self, name):
        entry = self.archive.getinfo(self.parts[name.lower()])
        if entry.file_size > MAXIMUM_PART:
            raise ValueError(f"{name} is too large")
        data = self.archive.read(entry)
        if b"<!DOCTYPE" in data[:4096]:
            raise ValueError(f"unexpected document type in {name}")
        return minidom.parseString(data)

    def sheet(self, name):
        return next((sheet for sheet in self.sheets if sheet.name == name), None)

    def data(self):
        """The workbook with the changes of its sheets."""
        changed = {sheet.part.lower(): sheet for sheet in self.sheets if sheet.changed}
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
            for entry in self.archive.infolist():
                data = self.archive.read(entry)
                name = entry.filename.lower()
                if name in changed:
                    data = changed[name].document.toxml(encoding="UTF-8")
                elif name == "xl/workbook.xml" and changed and any(sheet.formulas for sheet in self.sheets):
                    data = recalculated(data)
                target.writestr(entry.filename, data)
        return output.getvalue()


def shown(data):
    """The workbook without the hidden window SOLIDWORKS gives a table it keeps inside a model."""
    source, output = zipfile.ZipFile(io.BytesIO(data)), io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for entry in source.infolist():
            part = source.read(entry)
            if entry.filename.lower() == "xl/workbook.xml":
                document = minidom.parseString(part)
                for group in children(document.documentElement, "bookViews"):
                    for view in children(group, "workbookView"):
                        if view.hasAttribute("visibility"):
                            view.removeAttribute("visibility")
                for item in children(document.documentElement, "oleSize"):
                    document.documentElement.removeChild(item)
                part = document.toxml(encoding="UTF-8")
            target.writestr(entry.filename, part)
    return output.getvalue()


def add_sheet(data, name, sheet, defined):
    """The workbook with one more worksheet (XML with plain cells), and `defined` {name: (row, column)} on it."""
    book = Workbook(data)
    taken = {other.name.casefold() for other in book.sheets}
    label = next(text for text in (name, *(f"{name[:27]} {i}" for i in range(2, 99))) if text.casefold() not in taken)
    part = next(f"xl/worksheets/sheet{i}.xml" for i in range(1, 999) if f"xl/worksheets/sheet{i}.xml" not in book.parts)
    documents = {key: book.xml(key) for key in ("[Content_Types].xml", "xl/workbook.xml", "xl/_rels/workbook.xml.rels")}
    types, main, relations = documents.values()

    def append(document, parent, tag, space, **attributes):
        prefix = document.documentElement.prefix
        item = document.createElementNS(space, f"{prefix}:{tag}" if prefix else tag)
        for key, value in attributes.items():
            item.setAttribute(key, value)
        parent.appendChild(item)
        return item

    append(types, types.documentElement, "Override", types.documentElement.namespaceURI, PartName=f"/{part}",
           ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml")
    append(relations, relations.documentElement, "Relationship", relations.documentElement.namespaceURI,
           Id="rIdCADParameters", Type=f"{RELATIONS}/worksheet", Target=part.removeprefix("xl/"))
    sheets = children(main.documentElement, "sheets")[0]
    numbers = [int(item.getAttribute("sheetId")) for item in children(sheets, "sheet")]
    item = append(main, sheets, "sheet", MAIN, name=label, sheetId=str(max(numbers) + 1))
    item.setAttributeNS(RELATIONS, "r:id", "rIdCADParameters")
    item.setAttribute("xmlns:r", RELATIONS)
    names = children(main.documentElement, "definedNames")
    if not names:
        names = [append(main, main.documentElement, "definedNames", MAIN)]
        main.documentElement.insertBefore(names[0], sheets.nextSibling)
    for key, (row, column) in defined.items():
        target = append(main, names[0], "definedName", MAIN, name=key)
        target.appendChild(main.createTextNode("'" + label.replace("'", "''") + f"'!${column_letters(column)}${row}"))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for entry in book.archive.infolist():
            document = next((document for key, document in documents.items() if key.lower() == entry.filename.lower()), None)
            target.writestr(entry.filename, document.toxml(encoding="UTF-8") if document else book.archive.read(entry))
        target.writestr(part, sheet)
    return output.getvalue()


def recalculated(book):
    """workbook.xml that asks Excel to calculate the formulas again when it opens the file."""
    document = minidom.parseString(book)
    for item in children(document.documentElement, "calcPr"):
        item.setAttribute("fullCalcOnLoad", "1")
    return document.toxml(encoding="UTF-8")


def write_file(path, data):
    """Replace `path` at once, so that no reader sees half of it."""
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.stem[:40]}-", delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(data)
            file.flush()
            os.chmod(temporary, path.stat().st_mode & 0o777 if path.exists() else 0o644)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


# ------------------------------------------------------------------ new workbooks

# Cell formats of a new workbook, by their place in STYLES.
TEXT, TITLE, HEADER, CONFIGURATION, NUMBER, NOTE, MARK = range(7)
STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="{MAIN}">
<fonts count="4"><font><sz val="11"/><name val="Calibri"/><family val="2"/></font>
<font><b/><sz val="13"/><name val="Calibri"/><family val="2"/></font>
<font><b/><sz val="11"/><name val="Calibri"/><family val="2"/></font>
<font><i/><sz val="11"/><color rgb="FF6B6B6B"/><name val="Calibri"/><family val="2"/></font></fonts>
<fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFDCE9F7"/><bgColor indexed="64"/></patternFill></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFFFF6D6"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border>
<border><left style="thin"><color rgb="FFC9D3DE"/></left><right style="thin"><color rgb="FFC9D3DE"/></right>
<top style="thin"><color rgb="FFC9D3DE"/></top><bottom style="thin"><color rgb="FFC9D3DE"/></bottom><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="7"><xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"/>
<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>
<xf numFmtId="49" fontId="2" fillId="2" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="bottom" textRotation="90"/></xf>
<xf numFmtId="49" fontId="2" fillId="2" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1"/>
<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"/>
<xf numFmtId="0" fontId="3" fillId="0" borderId="0" xfId="0" applyFont="1"/>
<xf numFmtId="49" fontId="2" fillId="3" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center"/></xf></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


def new_sheet(rows, widths=(), header=None, frozen=None, choices=(), heights=None):
    """worksheet XML. `rows`: [(number, [(column, value, style)])]; `choices`: [(range, values)]."""
    out = [f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<worksheet xmlns="{MAIN}">']
    if frozen:
        row, column = frozen
        split = (f' xSplit="{column - 1}"' if column > 1 else "") + (f' ySplit="{row - 1}"' if row > 1 else "")
        pane = "bottomRight" if row > 1 and column > 1 else "bottomLeft" if row > 1 else "topRight"
        out.append(f'<sheetViews><sheetView workbookViewId="0"><pane{split} topLeftCell="{reference(row, column)}" '
                   f'activePane="{pane}" state="frozen"/></sheetView></sheetViews>')
    if widths:
        out.append("<cols>" + "".join(f'<col min="{i}" max="{i}" width="{width}" customWidth="1"/>'
                                      for i, width in enumerate(widths, 1)) + "</cols>")
    out.append("<sheetData>")
    for number, cells in rows:
        height = (heights or {}).get(number)
        out.append(f'<row r="{number}"' + (f' ht="{height}" customHeight="1"' if height else "") + ">")
        for column, value, style in cells:
            at = f'<c r="{reference(number, column)}" s="{style}"'
            if value is None or value == "":
                out.append(at + "/>")
            elif isinstance(value, (int, float)):
                out.append(f"{at}><v>{repr(float(value)).removesuffix('.0')}</v></c>")
            else:
                out.append(f'{at} t="inlineStr"><is><t xml:space="preserve">{escape(str(value))}</t></is></c>')
        out.append("</row>")
    out.append("</sheetData>")
    if choices:
        out.append(f'<dataValidations count="{len(choices)}">' + "".join(
            f'<dataValidation type="list" allowBlank="1" showErrorMessage="0" sqref={quoteattr(where)}>'
            f'<formula1>{escape(chr(34) + ",".join(values) + chr(34))}</formula1></dataValidation>'
            for where, values in choices) + "</dataValidations>")
    out.append("</worksheet>")
    return "".join(out)


def new_workbook(sheets, names):
    """A workbook of [(sheet name, worksheet XML)] with defined `names` {name: (sheet name, row, column)}."""
    types = "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-'
                    'officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1, len(sheets) + 1))
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    package = "http://schemas.openxmlformats.org/package/2006"
    defined = "".join(
        f"<definedName name={quoteattr(name)}>" + escape("'" + sheet.replace("'", "''") + "'")
        + f"!${column_letters(column)}${row}</definedName>" for name, (sheet, row, column) in sorted(names.items()))
    parts = {
        "[Content_Types].xml": f'{head}<Types xmlns="{package}/content-types"><Default Extension="rels" ContentType='
            '"application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" '
            'ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.'
            f'openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>{types}<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>',
        "_rels/.rels": f'{head}<Relationships xmlns="{package}/relationships"><Relationship Id="rId1" '
            f'Type="{RELATIONS}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'{head}<workbook xmlns="{MAIN}" xmlns:r="{RELATIONS}"><sheets>' + "".join(
            f'<sheet name={quoteattr(name)} sheetId="{i}" r:id="rId{i}"/>' for i, (name, _) in enumerate(sheets, 1))
            + f"</sheets><definedNames>{defined}</definedNames></workbook>",
        "xl/_rels/workbook.xml.rels": f'{head}<Relationships xmlns="{package}/relationships">' + "".join(
            f'<Relationship Id="rId{i}" Type="{RELATIONS}/worksheet" Target="worksheets/sheet{i}.xml"/>'
            for i in range(1, len(sheets) + 1))
            + f'<Relationship Id="rId{len(sheets) + 1}" Type="{RELATIONS}/styles" Target="styles.xml"/></Relationships>',
        "xl/styles.xml": STYLES,
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in parts.items():
            archive.writestr(name, text)
        for i, (_, text) in enumerate(sheets, 1):
            archive.writestr(f"xl/worksheets/sheet{i}.xml", text)
    return output.getvalue()
