"""Excel design tables: one parametric model, its configurations driven from a workbook.

Windows SOLIDWORKS keeps a design table inside the model and edits it with Windows Excel, which this
port does not have. Here the table is a workbook next to the model, in the same layout and with the same
keywords, edited in Excel for Mac:

       A               B               C                   D                  E
  1    Design Table for: plate
  2                    D1@Sketch1      $STATE@Fillet1      $PRP@Number        $LIBRARY:MATERIAL@plate
  3    Small           80              S                   P-001              solidworks materials:AISI 304
  4    Large           120             U                   P-002              ...

- Insert or Edit Design Table in SOLIDWORKS makes or opens the workbook. A table already kept inside the
  model becomes the workbook, with its formatting and formulas.
- Saving the workbook applies what changed in it to the model: dimensions, suppressed features and
  components, component configurations, materials, colours, custom properties, and new configurations for
  new rows. One Undo in SOLIDWORKS takes it all back.
- An edit not saved yet is read from the open Excel window ("live": false in "design_tables" turns this off),
  as soon as the user pauses after a key or a click. Only the time of the input is known, never which key.
  Only new values of cells the model already agreed with are taken from there: a new row, a new column, a
  cleared cell and a cell that makes no sense wait for the save. The workbook file is not saved for the user.
  When Excel closes the workbook without saving, the user chooses which side is right.
- With "update_table" on, a change made in SOLIDWORKS goes into the workbook: into the open window when
  Excel has it open (macOS asks once for permission), otherwise into the file.

The last state in which table and model agreed is remembered for every cell, so that each side only sends
what changed on it. A formula is never overwritten.
"""
from ctypes import c_double, c_int32, c_uint32, CDLL
import json
import math
import os
from pathlib import Path
import re
import select
import struct
import subprocess as sp
import sys
from threading import Event, Thread
import time
from typing import NamedTuple
import unicodedata
from urllib.parse import unquote
from xml.parsers.expat import ExpatError
import zipfile

from design_table_texts import TEXTS, texts_for
from embedded_table import embedded_workbook
from launcher_runtime import write_json
from solidworks_com import Bridge, ComError, Typed, texts
from windows_image import open_image
import workbook as xlsx

# sldresu.dll holds the keywords as one text of 31 lines and the values as one of nine, in this order.
KEYWORDS = ("PARTNUMBER", "COMMENT", "NEVER_EXPAND_IN_BOM", "STATE", "CONFIGURATION", "SHOW", "PRP", "USER_NOTES",
            "COLOR", "PARENT", "TOLERANCE", "SW-MASS", "SW-COG", "DISPLAYSTATE", "DESCRIPTION", "HW-SIZE", "FIXED",
            "X_AXIS", "Y_AXIS", "Z_AXIS", "THREAD_CALLOUT", "VALUE", "UPPERLIMIT_DISTANCE", "LOWERLIMIT_DISTANCE",
            "UPPERLIMIT_ANGLE", "LOWERLIMIT_ANGLE", "ENVELOPE", "LIBRARY:MATERIAL", "ENABLE", "SKIP", "PROFILE_SIZE")
VALUES = ("YES", "NO", "SUPPRESSED", "UNSUPPRESSED", "LIGHTWEIGHT", "RESOLVED", "$CONFIGURATION", "$DOCUMENT", "$PARENT")
DIMENSION = "DIMENSION"
SUPPORTED = {DIMENSION, "STATE", "CONFIGURATION", "PRP", "LIBRARY:MATERIAL", "COLOR", "DESCRIPTION", "COMMENT",
             "PARTNUMBER", "PARENT", "NEVER_EXPAND_IN_BOM"}
IGNORED = {"USER_NOTES"}
FAMILY, LIST = "Family", "CADParameters"  # defined names: the table's corner and the list of parameters

# SOLIDWORKS API constants.
PART, ASSEMBLY = 1, 2
SPECIFIED = 3  # swSpecifyConfiguration, swSetValue_InSpecificConfigurations
DO_NOT_ACTIVATE = 128
TEXT_PROPERTY, REPLACE_VALUE = 30, 2
RESOLVED, SUPPRESSED = 2, 0
DRIVEN = 1
WARNING, INFORMATION, QUESTION = 1, 2, 3
OK, YES_NO, HIT_YES = 2, 5, 6
USER_PART_NUMBER = 8
MATERIALS = "SOLIDWORKS Materials"
PART_NUMBER = {2: "$CONFIGURATION", 1: "$DOCUMENT", 4: "$PARENT"}

EVERYTHING = 24  # a new table lists all dimensions of a model that has no more than this
MOST_PARAMETERS, SECONDS_TO_LIST = 3000, 25
# Seconds between looks into the Excel window: when input is noticed (a look follows it anyway), when it
# cannot be noticed, and after a look that Excel did not answer.
LOOK, LOOK_BLIND, LOOK_AGAIN = 5, 1, 10
TICK, QUIET = 0.1, 0.12  # how often input is checked while a table is open in Excel, and the pause that ends it
SLOW, PATIENCE = 5, 3  # a model that takes longer to change waits for this pause in the input
MOST_TIMEOUTS, AFTER_TIMEOUTS = 2, 60  # answers missed in a row before SOLIDWORKS is let go, and seconds until the next try
IDLE = 5  # seconds between looks for a model with a known table while none is open
MARGIN, MOST_CELLS = (20, 5), 20000  # rows and columns read beyond the saved table; a larger one waits for a save
NOT_FEATURES = re.compile(r"Folder$|Light$|Cabinet$|^(OriginProfileFeature|RefPlane|RefAxis|RefPoint|CoordSys|MateGroup|"
                          r"Reference|ReferencePattern|ProfileFeature|3DProfileFeature|Attribute|AnnotationViewFeat|"
                          r"NativeConfigurationTableFeature|DesignTableFeature)$")


class Words:
    """The keywords of every language SOLIDWORKS has installed, and the texts of the interface language."""

    def __init__(self, program=None, language="english"):
        self.texts = texts_for(language)
        self.keywords = {f"${word}".casefold(): word for word in KEYWORDS}
        self.values = {word.casefold(): word for word in VALUES}
        self.local = {word: f"${word}" for word in KEYWORDS}
        self.title = "Design Table for: "
        tables = {}
        for folder in sorted((program / "lang").iterdir()) if program else ():
            try:
                with open_image(folder / "sldresu.dll") as image:
                    tables[folder.name] = image.strings()
            except (OSError, ValueError, struct.error):
                pass
        # The numbers of the texts differ between releases; English shows where they are.
        english = tables.get("english", {})
        places = [next((number for number, text in english.items() if text.startswith(start)), None)
                  for start in ("$PARTNUMBER\n", "YES\nNO\nSUPPRESSED\n", "Design Table for: ")]
        for name, strings in tables.items():
            keywords, values = (strings.get(place, "").strip().split("\n") for place in places[:2])
            if len(keywords) == len(KEYWORDS) and all(word.startswith("$") for word in keywords):
                self.keywords.update(zip((word.casefold() for word in keywords), KEYWORDS))
                if name == language:
                    self.local = dict(zip(KEYWORDS, keywords))
                    self.title = strings.get(places[2], self.title)
            if len(values) == len(VALUES):
                self.values.update(zip((word.casefold() for word in values), VALUES))


class Column(NamedTuple):
    kind: str
    target: str
    header: str

    @property
    def key(self):
        return f"{self.kind}@{self.target}".casefold()


def parse_header(text, words):
    """The parameter a header names; None for a comment column."""
    text = str(text).strip()
    if text.startswith("$"):
        keyword, _, target = text.partition("@")
        kind = words.keywords.get(keyword.strip().casefold())
        target = target.strip().strip('"')
        return Column(kind or "?", target, text) if kind not in IGNORED else None
    return Column(DIMENSION, text, text) if "@" in text[1:] else None


def same_number(one, other):
    return math.isclose(one, other, rel_tol=1e-9, abs_tol=1e-9)


def as_text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return xlsx.plain_number(value) if isinstance(value, (int, float)) else str(value).strip()


def interpret(column, value, words):
    """A cell as the value it stands for; None for a cell that leaves the parameter as it is."""
    text = as_text(value)
    if column.kind in (DIMENSION, "COLOR"):
        if not text:
            return None
        if isinstance(value, bool):
            raise ValueError("number")
        try:
            number = float(text.replace(",", ".").lstrip("*"))
        except ValueError:
            raise ValueError("number") from None
        if not math.isfinite(number):
            raise ValueError("number")
        return number
    if column.kind == "STATE":
        word = words.values.get(text.casefold(), text.upper())
        if word in ("", "0", "U", "UNSUPPRESSED", "FALSE", "R", "RESOLVED", "L", "LIGHTWEIGHT"):
            return "U"
        if word in ("1", "S", "SUPPRESSED", "TRUE"):
            return "S"
        raise ValueError("state")
    if column.kind == "NEVER_EXPAND_IN_BOM":
        return "Y" if words.values.get(text.casefold(), text.upper()) in ("Y", "YES", "1", "TRUE") else "N"
    if column.kind == "PARTNUMBER":
        word = words.values.get(text.casefold(), text)
        return {"$C": "$CONFIGURATION", "$D": "$DOCUMENT", "$P": "$PARENT", "": "$CONFIGURATION"}.get(word.upper(), word)
    if column.kind in ("CONFIGURATION", "LIBRARY:MATERIAL") and not text:
        return None
    return text


def same(column, one, other):
    if one is None or other is None:
        return one is other
    if isinstance(one, float) and isinstance(other, float):
        return same_number(one, other)
    one, other = str(one), str(other)
    if column.kind == "LIBRARY:MATERIAL":
        (left, *_), (right, *_) = one.split(":")[::-1], other.split(":")[::-1]
        return left.casefold() == right.casefold() and (
            ":" not in one or ":" not in other or one.casefold() == other.casefold())
    if column.kind == "CONFIGURATION":
        return one.casefold() == other.casefold()
    # Windows marks a text of a configuration it has not rebuilt with an asterisk.
    return one == other or one.removeprefix("*") == other.removeprefix("*")


class Change(NamedTuple):
    """A cell to set in the workbook."""
    sheet: str
    row: int
    column: int
    value: object


class Table:
    """The design table of a workbook; `view` holds the cells of its sheet as the Excel window has them now."""

    def __init__(self, data, words, view=None):
        self.book, self.words = xlsx.Workbook(data), words
        name, self.header_row, self.first = self.book.names.get(FAMILY, (None, 2, 1))
        self.sheet = self.book.sheet(name) or self.book.sheets[0]
        if view:
            self.sheet.cells, self.sheet.formulas = dict(view.cells), set(view.formulas)
        self.columns, self.rows, self.duplicates = {}, {}, []
        for (row, column), value in sorted(self.sheet.cells.items()):
            if row == self.header_row and column > self.first:
                parsed = parse_header(value, words)
                if parsed and parsed.key not in {other.key for other in self.columns.values()}:
                    self.columns[column] = parsed
            elif column == self.first and row > self.header_row:
                name = as_text(value)
                if name in self.rows:
                    self.duplicates.append(name)
                elif name:
                    self.rows[name] = row

    def raw(self, configuration, column):
        return self.sheet.cells.get((self.rows[configuration], column))

    def fixed(self, configuration, column):
        return (self.rows[configuration], column) in self.sheet.formulas

    def wanted(self):
        """Headers the user marked in the list of parameters: [(header, its mark)]."""
        name, row, column = self.book.names.get(LIST, (None, 0, 0))
        sheet = self.book.sheet(name)
        if sheet is None:
            return []
        return [(str(sheet.cells[number, column + 1]), Change(sheet.name, number, column, None))
                for number, at in sorted(sheet.cells) if at == column and number > row
                and (number, column + 1) in sheet.cells]

    def next_row(self):
        return max([self.header_row, *self.rows.values(),
                    *(row for row, column in self.sheet.cells if column == self.first)]) + 1

    def next_column(self):
        return max([self.first, *(column for row, column in self.sheet.cells if row == self.header_row)]) + 1


def merge(table, model, base, configurations, reverse):
    """Who changed what since `base`: ({cell: value for the model}, {cell: value for the table}).

    `table` and `model` are {(configuration, column key): (column, value)}; cells equal on both sides need
    nothing. Where both changed, the table wins: it drives the model. Without `reverse` it always does.
    """
    to_model, to_table = {}, {}
    for cell, (column, wanted) in table.items():
        if cell[0] not in configurations or cell not in model:
            continue
        present = model[cell][1]
        if same(column, wanted, present):
            continue
        if wanted is None:
            to_table[cell] = present  # a blank cell shows the model's value
        elif not reverse or cell not in base or not same(column, wanted, base[cell]):
            to_model[cell] = wanted
        else:
            to_table[cell] = present
    return to_model, to_table


class Model:
    """The open document of a table, through the SOLIDWORKS API."""

    def __init__(self, document, words):
        self.document, self.words = document, words
        self.kind = document.call("GetType")
        self.extension = document.get("Extension")
        self.configurations = document.call("GetConfigurationNames") or []
        self.trouble = {}  # column key: why it cannot be read
        self.expressions = {}  # (configuration, column key): "SW-Mass@..." behind a property's value

    @property
    def title(self):
        return re.sub(r"\.sld(prt|asm)$", "", self.document.call("GetTitle"), flags=re.I)

    def configuration(self, name):
        return self.document.call("GetConfigurationByName", name)

    def each(self, read):
        return {name: read(self.configuration(name)) for name in self.configurations}

    def components(self, name):
        """{component name<instance>: (configuration, suppressed)} of one configuration."""
        root = self.configuration(name).call("GetRootComponent3", False)
        found = {}
        for child in (root.call("GetChildren") if root else None) or []:
            plain, _, instance = child.get("Name2").rpartition("-")
            found[f"{plain}<{instance}>".casefold()] = (
                f"{plain}<{instance}>", child.get("ReferencedConfiguration"),
                "S" if child.call("GetSuppression2") == SUPPRESSED else "U")
        return found

    def read(self, columns):
        """{(configuration, column key): (column, value)}; what cannot be read goes to `trouble`."""
        found, components, colours = {}, None, None
        self.trouble, self.expressions = {}, {}
        names, managers = texts(self.configurations), {}
        for column in columns:
            values = None
            if column.kind == DIMENSION:
                dimension = self.document.call("Parameter", column.target)
                if dimension:
                    values = dict(zip(self.configurations, map(float, dimension.call("GetValue3", SPECIFIED, names))))
            elif column.kind in ("STATE", "CONFIGURATION") and re.search(r"<\d+>$", column.target):
                if components is None:
                    components = {name: self.components(name) for name in self.configurations}
                place = 2 if column.kind == "STATE" else 1
                target = column.target.casefold()
                if any(target in parts for parts in components.values()):
                    values = {name: parts[target][place] if target in parts else None
                              for name, parts in components.items()}
            elif column.kind == "STATE":
                feature = self.document.call("FeatureByName", column.target)
                if feature:
                    values = {name: "S" if state else "U" for name, state in
                              zip(self.configurations, feature.call("IsSuppressed2", SPECIFIED, names))}
            elif column.kind == "PRP":
                values = {}
                for name in self.configurations:
                    if name not in managers:
                        managers[name] = self.properties(name)
                    raw, shown = managers[name].get(column.target.casefold(), ("", ""))
                    values[name] = as_text(shown)
                    self.expressions[name, column.key] = as_text(raw)
            elif column.kind == "LIBRARY:MATERIAL" and self.kind == PART:
                values = {}
                for name in self.configurations:
                    material, library = self.document.call("GetMaterialPropertyName2", name)
                    if (library or "").casefold() == MATERIALS.casefold():
                        library = MATERIALS
                    values[name] = f"{library}:{material}" if material and library else material or None
            elif column.kind == "COLOR":
                if colours is None:
                    colours = self.colours()
                values = colours
            elif column.kind == "DESCRIPTION":
                values = self.each(lambda item: as_text(item.get("Description")))
            elif column.kind == "COMMENT":
                values = self.each(lambda item: as_text(item.get("Comment")))
            elif column.kind == "PARTNUMBER":
                values = self.each(lambda item: PART_NUMBER.get(item.get("BOMPartNoSource"))
                                   or as_text(item.get("AlternateName")))
            elif column.kind == "PARENT":
                values = self.each(lambda item: (lambda parent: parent.get("Name") if parent else "")(
                    item.call("GetParent")))
            elif column.kind == "NEVER_EXPAND_IN_BOM":
                values = self.each(lambda item: "Y" if item.get("ChildComponentDisplayInBOM") == 1 else "N")
            else:
                self.trouble[column.key] = "unsupported"
                continue
            if values is None:
                self.trouble[column.key] = "missing"
                continue
            found.update({(name, column.key): (column, value) for name, value in values.items()})
        return found

    def properties(self, configuration):
        """{lower-case name: (text, what it shows)}; "cached" leaves other configurations as they are."""
        manager = self.extension.get("CustomPropertyManager", configuration)
        found = {}
        for name in manager.call("GetNames") or []:
            _, raw, shown, *_ = manager.call("Get6", name, True)
            found[name.casefold()] = (raw, shown)
        return found

    def colours(self):
        found = {}
        for name in self.configurations:
            values = self.extension.call("GetMaterialPropertyValues", SPECIFIED, texts([name]))
            found[name] = float(sum(round(part * 255) << shift for part, shift in zip(values, (0, 8, 16)))) if values else None
        return found

    def add(self, name, parent, description):
        manager = self.document.get("ConfigurationManager")
        made = manager.call("AddConfiguration2", name, "", "", DO_NOT_ACTIVATE, parent, description, False)
        if made:
            self.configurations.append(name)
        return bool(made)

    def write(self, changes):
        """Set {(configuration, key): (column, value)}; returns [(configuration, column, reason)]."""
        refused, dimensions, states, components = [], {}, {}, {}
        for (name, _), (column, value) in changes.items():
            part_of_assembly = re.search(r"<\d+>$", column.target)
            if column.kind == DIMENSION:
                dimensions.setdefault((column, value), []).append(name)
            elif column.kind in ("STATE", "CONFIGURATION") and part_of_assembly:
                components.setdefault(name, []).append((column, value))
            elif column.kind == "STATE":
                states.setdefault((column, value), []).append(name)
            elif not self.attempt(self.write_one, name, column, value):
                refused.append((name, column, "rejected"))
        for (column, value), names in dimensions.items():
            if not self.attempt(self.write_dimension, names, column, value):
                refused += [(name, column, "rejected") for name in names]
        for (column, value), names in states.items():
            if not self.attempt(self.write_state, names, column, value):
                refused += [(name, column, "rejected") for name in names]
        if components:
            refused += self.write_components(components)
        return refused

    @staticmethod
    def attempt(write, *arguments):
        try:
            return write(*arguments)
        except ComError as error:
            if error.gone or error.code == "timeout":
                raise
            return False

    def write_dimension(self, names, column, value):
        dimension = self.document.call("Parameter", column.target)
        return bool(dimension) and dimension.call("SetValue3", value, SPECIFIED, texts(names)) == 0

    def write_state(self, names, column, value):
        feature = self.document.call("FeatureByName", column.target)
        return bool(feature and feature.call("SetSuppression2", 0 if value == "S" else 1, SPECIFIED, texts(names)))

    def write_one(self, name, column, value):
        if column.kind == "PRP":
            manager = self.extension.get("CustomPropertyManager", name)
            return manager.call("Add3", column.target, TEXT_PROPERTY, value, REPLACE_VALUE) == 0
        if column.kind == "LIBRARY:MATERIAL":
            library, _, material = value.rpartition(":")
            self.document.call("SetMaterialPropertyName2", name, library.strip() or MATERIALS, material.strip())
            return (self.document.call("GetMaterialPropertyName2", name)[0] or "").casefold() == material.strip().casefold()
        if column.kind == "COLOR":
            if not 0 <= value < 1 << 24:
                return False
            values = self.extension.call("GetMaterialPropertyValues", SPECIFIED, texts([name]))
            values[:3] = [(int(value) >> shift & 255) / 255 for shift in (0, 8, 16)]
            self.extension.call("SetMaterialPropertyValues", Typed("r8[]", values), SPECIFIED, texts([name]))
            return True
        item = self.configuration(name)
        if column.kind == "DESCRIPTION":
            item.put("Description", value)
        elif column.kind == "COMMENT":
            item.put("Comment", value)
        elif column.kind == "NEVER_EXPAND_IN_BOM":
            item.put("ChildComponentDisplayInBOM", 1 if value == "Y" else 2)
        elif column.kind == "PARTNUMBER":
            source = next((number for number, word in PART_NUMBER.items() if word == value), None)
            if source is None:
                item.put("AlternateName", value)
            item.put("UseAlternateNameInBOM", source is None)
            item.put("BOMPartNoSource", source or USER_PART_NUMBER)
        else:
            return False
        return True

    def write_components(self, wanted):
        """A component's state belongs to the configuration shown, so each one is shown in turn."""
        refused = []
        before = self.document.get("ConfigurationManager").get("ActiveConfiguration").get("Name")
        for name, cells in wanted.items():
            if not self.document.call("ShowConfiguration2", name) and name != before:
                refused += [(name, column, "rejected") for column, _ in cells]
                continue
            present = {}
            for component in self.document.call("GetComponents", True) or []:
                plain, _, instance = component.get("Name2").rpartition("-")
                present[f"{plain}<{instance}>".casefold()] = component
            for column, value in sorted(cells, key=lambda cell: cell[0].kind == "STATE" and cell[1] == "S"):
                component = present.get(column.target.casefold())

                def put(component=component, column=column, value=value):
                    if component is None:
                        return False
                    if column.kind == "STATE":
                        component.call("SetSuppression2", SUPPRESSED if value == "S" else RESOLVED)
                        return (component.call("GetSuppression2") == SUPPRESSED) == (value == "S")
                    component.put("ReferencedConfiguration", value)
                    return component.get("ReferencedConfiguration").casefold() == value.casefold()

                if not self.attempt(put):
                    refused.append((name, column, "rejected"))
        self.document.call("ShowConfiguration2", before)
        return refused

    def parameters(self):
        """Every parameter a table could hold: [Column], in the order of the model."""
        local, columns, seen = self.words.local, [], set()
        until = time.monotonic() + SECONDS_TO_LIST

        def add(kind, target, header=None):
            column = Column(kind, target, header or (f"{local[kind]}@{target}" if target else local[kind]))
            if column.key not in seen:
                seen.add(column.key)
                columns.append(column)

        manager = self.document.get("FeatureManager")
        for feature in manager.call("GetFeatures", False) or []:
            if time.monotonic() > until or len(columns) > MOST_PARAMETERS:
                break
            shown = feature.call("GetFirstDisplayDimension")
            while shown:
                dimension = shown.call("GetDimension2", 0)
                if dimension and dimension.get("DrivenState") != DRIVEN:
                    name = "@".join(dimension.get("FullName").split("@")[:2])
                    add(DIMENSION, name, name)
                shown = feature.call("GetNextDisplayDimension", shown)
            if not NOT_FEATURES.search(feature.call("GetTypeName2")):
                add("STATE", feature.get("Name"))
        if self.kind == ASSEMBLY:
            for name in self.configurations:
                for label, _, _ in self.components(name).values():
                    add("CONFIGURATION", label)
                    add("STATE", label)
        else:
            add("LIBRARY:MATERIAL", self.title)
            add("COLOR", "")
        for kind in ("DESCRIPTION", "COMMENT", "PARTNUMBER", "NEVER_EXPAND_IN_BOM"):
            add(kind, "")
        names = {}
        for name in self.configurations:
            for other in self.extension.get("CustomPropertyManager", name).call("GetNames") or []:
                names.setdefault(other.casefold(), other)
        for name in names.values():
            add("PRP", name)
        return columns


def first_columns(columns, values, configurations, kind):
    """What a new table starts with: whatever differs between configurations, the dimensions of a small
    model, and the material of a part."""

    def differs(column):
        cells = {name: values[name, column.key][1] for name in configurations if (name, column.key) in values}
        if column.kind == "DESCRIPTION" and all(name == cell for name, cell in cells.items()):
            return False  # SOLIDWORKS describes a configuration by its name until the user does
        first = next(iter(cells.values()), None)
        return any(not same(column, first, cell) for cell in cells.values())

    few = sum(column.kind == DIMENSION for column in columns) <= EVERYTHING
    chosen = [column for column in columns if differs(column) and column.kind not in ("COLOR", "COMMENT")
              or column.kind == DIMENSION and few or column.kind == "LIBRARY:MATERIAL" and kind == PART]
    if not any(column.kind == DIMENSION for column in chosen):
        chosen = [column for column in columns if column.kind == DIMENSION][:EVERYTHING] + chosen
    return chosen


def cell_value(value):
    """A model's value as it goes into a cell."""
    return float(format(value, ".12g")) if isinstance(value, float) else value


def list_sheet(columns, values, active, words, plain=False):
    """The sheet that lists the parameters a table can take; `plain` without the formats of a new workbook."""
    rows = [(1, [(1, words.texts["hint"], xlsx.NOTE)]),
            (2, [(index, words.texts[name], xlsx.CONFIGURATION) for index, name in enumerate(("add", "parameter", "value"), 1)])]
    for number, column in enumerate(columns, 3):
        value = cell_value(values.get((active, column.key), (column, None))[1])
        rows.append((number, [(1, None, xlsx.MARK), (2, column.header, xlsx.TEXT),
                              (3, value, xlsx.NUMBER if isinstance(value, float) else xlsx.TEXT)]))
    if plain:
        rows = [(number, [(column, value, 0) for column, value, _ in cells]) for number, cells in rows]
    return xlsx.new_sheet(rows, (12, 46, 30), frozen=(3, 1))


def converted_table(data, model, words):
    """The workbook of a table that was inside the model, with the list of the parameters it could take."""
    data = xlsx.shown(data)
    present = {column.key for column in Table(data, words).columns.values()}
    columns = [column for column in model.parameters() if column.key not in present]
    values = model.read(columns)
    active = model.document.get("ConfigurationManager").get("ActiveConfiguration").get("Name")
    rest = [column for column in columns if column.key not in model.trouble]
    return xlsx.add_sheet(data, words.texts["parameters"][:31], list_sheet(rest, values, active, words, plain=True), {LIST: (2, 1)})


def new_table(model, words):
    """A workbook for a model that has no table yet."""
    columns = model.parameters()
    values = model.read(columns)
    columns = [column for column in columns if column.key not in model.trouble]
    chosen = first_columns(columns, values, model.configurations, model.kind)
    keys = {column.key for column in chosen}
    active = model.document.get("ConfigurationManager").get("ActiveConfiguration").get("Name")
    title = xlsx.TITLE
    rows = [(1, [(1, f"{words.title}{model.title}", title)]),
            (2, [(1, None, xlsx.HEADER), *((index, column.header, xlsx.HEADER) for index, column in enumerate(chosen, 2))])]
    for number, name in enumerate(model.configurations, 3):
        cells = [(1, name, xlsx.CONFIGURATION)]
        for index, column in enumerate(chosen, 2):
            value = cell_value(values.get((name, column.key), (column, None))[1])
            cells.append((index, value, xlsx.NUMBER if column.kind in (DIMENSION, "COLOR") else xlsx.TEXT))
        rows.append((number, cells))
    longest = max([len(column.header) for column in chosen], default=8)
    widths = [max(18, *(min(40, len(name) + 3) for name in model.configurations)),
              *(30 if column.kind == "LIBRARY:MATERIAL" else 14 if column.kind == "PRP" else 11 for column in chosen)]
    choices = [(f"{xlsx.reference(3, index)}:{xlsx.reference(500, index)}", ("U", "S"))
               for index, column in enumerate(chosen, 2) if column.kind == "STATE"]
    main, others = words.texts["table"][:31], words.texts["parameters"][:31]
    rest = [column for column in columns if column.key not in keys]
    sheets = [(main, xlsx.new_sheet(rows, widths, frozen=(3, 2), choices=choices,
                                    heights={1: 22, 2: min(260, 30 + 6 * longest)})),
              (others, list_sheet(rest, values, active, words))]
    return xlsx.new_workbook(sheets, {FAMILY: (main, 2, 1), LIST: (others, 2, 1)})


class View(NamedTuple):
    """What the Excel window holds: "saved" (as the file), "unsaved" (`cells` count), "closed", "away" (not asked), "unreadable" or "denied"."""
    state: str
    cells: dict = {}
    formulas: frozenset = frozenset()


class Excel:
    """Microsoft Excel for Mac."""

    bundle = "com.microsoft.Excel"

    @classmethod
    def open(cls, path):
        if sp.run(["/usr/bin/open", "-b", cls.bundle, path], stderr=sp.DEVNULL).returncode:
            sp.run(["/usr/bin/open", path], stderr=sp.DEVNULL)

    @staticmethod
    def running():
        return not sp.run(["/usr/bin/pgrep", "-x", "Microsoft Excel"], stdout=sp.DEVNULL).returncode

    @staticmethod
    def has_open(path):
        """Excel keeps an owner file next to a workbook it has open."""
        return path.with_name(f"~${path.name}").exists()

    @staticmethod
    def literal(value):
        if value is None:
            return '""'
        if isinstance(value, (int, float)):
            return xlsx.plain_number(value)
        return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'

    @classmethod
    def script(cls, name, changes):
        """Set the cells in the open window; save only when the user had nothing unsaved in it."""
        book = f"workbook {cls.literal(name)}"
        lines = ['tell application id "com.microsoft.Excel"', "with timeout of 110 seconds",
                 f"set wasSaved to saved of {book}"]
        for change in changes:
            cell = f"range {cls.literal(xlsx.reference(change.row, change.column))} of worksheet " \
                   f"{cls.literal(change.sheet)} of {book}"
            lines.append(f"if not (has formula of {cell}) then set value of {cell} to {cls.literal(change.value)}")
        return "\n".join([*lines, f"if wasSaved then save {book}", "end timeout", "end tell", ""])

    # Started once and asked over its standard input, because starting osascript takes longer than the look.
    # A request is [book, sheet, area, seconds, only in front], an answer ["closed"], ["saved"], ["away"],
    # ["error", number, text] or ["cells", path, formulas, [[row, column, value of a formula]]], both as one
    # line of JSON. "away" means that the input was for another program: Excel is not in front and was not at
    # the request before either, so that an edit followed by a quick switch to SOLIDWORKS still counts.
    # `formula` gives a constant as Excel stores it, whatever the number format and the language are.
    READER = """use framework "Foundation"
use scripting additions

property wasInFront : true

on look(bookName, sheetName, cellArea, waitSeconds, onlyInFront)
if application id "com.microsoft.Excel" is not running then return {"closed"}
try
set isInFront to ((path to frontmost application) as text) ends with "Microsoft Excel.app:"
set isAway to onlyInFront and not isInFront and not wasInFront
set wasInFront to isInFront
if isAway then return {"away"}
tell application id "com.microsoft.Excel"
with timeout of waitSeconds seconds
if saved of workbook bookName then return {"saved"}
set bookPath to (full name of workbook bookName) as text
set allFormulas to formula of range cellArea of worksheet sheetName of workbook bookName
end timeout
end tell
set hasFormulas to false
repeat with i from 1 to count of allFormulas
repeat with oneFormula in item i of allFormulas
if (contents of oneFormula) starts with "=" then set hasFormulas to true
end repeat
end repeat
if hasFormulas then
tell application id "com.microsoft.Excel"
with timeout of waitSeconds seconds
set allValues to value of range cellArea of worksheet sheetName of workbook bookName
end timeout
end tell
end if
set foundValues to {}
if hasFormulas then
repeat with i from 1 to count of allFormulas
set rowFormulas to item i of allFormulas
set rowValues to item i of allValues
repeat with j from 1 to count of rowFormulas
set oneFormula to item j of rowFormulas
if class of oneFormula is text and oneFormula starts with "=" then
set oneValue to item j of rowValues
if class of oneValue is not in {integer, real, boolean, text} then set oneValue to missing value
set end of foundValues to {i, j, oneValue}
end if
end repeat
end repeat
end if
return {"cells", bookPath, allFormulas, foundValues}
on error errorText number errorNumber
return {"error", errorNumber, errorText}
end try
end look

set requests to current application's NSFileHandle's fileHandleWithStandardInput()
set answers to current application's NSFileHandle's fileHandleWithStandardOutput()
set lineEnd to (current application's NSString's stringWithString:linefeed)'s dataUsingEncoding:4
repeat
set request to requests's availableData()
if (request's |length|()) as integer is 0 then exit repeat
set asked to (current application's NSJSONSerialization's JSONObjectWithData:request options:0 |error|:(missing value)) as list
set found to my look(item 1 of asked, item 2 of asked, item 3 of asked, item 4 of asked, (item 5 of asked) as boolean)
answers's writeData:(current application's NSJSONSerialization's dataWithJSONObject:found options:0 |error|:(missing value))
answers's writeData:lineEnd
end repeat
"""
    MOST_ANSWERS = 2000  # then a new reader starts: AppleScript does not give memory back while it runs
    reader, answered = None, 0

    @classmethod
    def ask_reader(cls, request, timeout):
        """One answer of the reader as text; raises OSError when there is none."""
        if cls.reader and (cls.reader.poll() is not None or cls.answered >= cls.MOST_ANSWERS):
            cls.stop()
        if cls.reader is None:
            cls.reader = sp.Popen(["/usr/bin/osascript", "-e", cls.READER], stdin=sp.PIPE, stdout=sp.PIPE,
                                  stderr=sp.DEVNULL, bufsize=0)
            cls.answered = 0
        try:
            cls.reader.stdin.write(json.dumps(request).encode() + b"\n")
            answer, until = bytearray(), time.monotonic() + timeout
            while not answer.endswith(b"\n"):
                if not select.select([cls.reader.stdout], [], [], max(0, until - time.monotonic()))[0]:
                    raise TimeoutError
                part = os.read(cls.reader.stdout.fileno(), 1 << 16)
                if not part:
                    raise BrokenPipeError
                answer += part
        except OSError:
            cls.stop()  # a late answer must not be taken for the next one
            raise
        cls.answered += 1
        return answer.decode()

    @classmethod
    def stop(cls):
        """End the reader, if there is one. Excel stays as it is."""
        reader, cls.reader = cls.reader, None
        if reader:
            reader.kill()
            reader.wait()
            reader.stdin.close()
            reader.stdout.close()

    seconds_since = None

    @classmethod
    def idle(cls):
        """Seconds since a key or the mouse button was last pressed in any program; None when macOS does not say.

        macOS tells only the time, not which key, and needs no permission for that."""
        if cls.seconds_since is None:
            cls.seconds_since = False
            if sys.platform == "darwin":
                try:
                    function = CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
                                    ).CGEventSourceSecondsSinceLastEventType
                    function.restype, function.argtypes = c_double, (c_int32, c_uint32)
                    cls.seconds_since = staticmethod(function)
                except (OSError, AttributeError):
                    pass
        if cls.seconds_since is False:
            return None
        return min(cls.seconds_since(0, event) for event in (1, 2, 10))  # button down and up, key down

    @staticmethod
    def same_file(shown, path):
        """Whether the path Excel shows (POSIX, with colons, or a OneDrive address) ends like this one."""
        def tail(parts):
            return [unicodedata.normalize("NFC", part).casefold() for part in parts[-2:]]

        return tail(re.split("[/:]", unquote(shown) if "://" in shown else shown)) == tail(path.parts)

    @classmethod
    def view(cls, path, sheet, area, patient=False, in_front=False):
        """The cells of `area` (it starts at A1) in the open window. Changes nothing in Excel.

        With `in_front` Excel is not asked while the user works in another program; the state is then "away".
        `patient` leaves the user time to answer macOS, which asks once whether Excel may be controlled."""
        seconds = 60 if patient else 2
        try:
            return cls.parse_view(cls.ask_reader([path.name, sheet, area, seconds, in_front], seconds + 3), path)
        except OSError:
            return View("unreadable")

    @classmethod
    def parse_view(cls, text, path):
        try:
            kind, *rest = json.loads(text)
            if kind in ("saved", "closed", "away"):
                return View(kind)
            if kind != "cells":
                return View("denied" if rest[0] == -1743 else "unreadable")
            shown, formulas, values = rest
            if not cls.same_file(shown, path):  # another workbook of the same name
                return View("unreadable")
            cells = {(row, column): value for row, line in enumerate(formulas, 1)
                     for column, value in enumerate(line, 1) if value not in (None, "")}
            for row, column, value in values:
                cells.pop((row, column), None)
                if value not in (None, ""):
                    cells[row, column] = value
            return View("unsaved", cells, frozenset((row, column) for row, column, _ in values))
        except (ValueError, TypeError, AttributeError, IndexError):
            return View("unreadable")

    @classmethod
    def write(cls, path, changes):
        """Change the open workbook; False when macOS or Excel does not let us."""
        try:
            return sp.run(["/usr/bin/osascript", "-"], input=cls.script(path.name, changes), text=True,
                          stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=150).returncode == 0
        except sp.TimeoutExpired:
            return False


class Link:
    """A model and its workbook."""

    def __init__(self, model, workbook, base=None, left_out=()):
        self.model, self.workbook = model, Path(workbook)  # Windows path, Mac path
        self.base = base  # {(configuration, column key): value} when they last agreed; None before that
        self.given = {}  # {(configuration, column key): time of the model's file when the model got the value}
        self.left_out = set(left_out)  # configurations whose rows the user removed
        self.seen = None  # state of the workbook file when last read
        self.active = False
        self.sent, self.reported = {}, None
        self.due, self.pause = 0, 3
        self.look_due, self.area = 0, None  # when to look into the Excel window; (stamp, sheet, cells to read)
        self.draft = self.applied = None  # the unsaved cells seen last, and those the model has got
        self.ahead = False  # the model holds an edit that the workbook file does not
        self.window = {}  # {(configuration, column key): value the unsaved window has from the model, not the file}
        self.lived = set()  # the cells whose unsaved edits went to the model
        self.cost = 0  # seconds the last edit took in SOLIDWORKS

    def forget_window(self):
        """The workbook file counts again, not what the Excel window held before."""
        self.draft = self.applied = None
        self.ahead, self.window, self.lived = False, {}, set()

    def stamp(self):
        try:
            state = self.workbook.stat()
            return state.st_mtime_ns, state.st_size
        except OSError:
            return None

    def stored(self):
        base = None if self.base is None else [[*cell, value] for cell, value in self.base.items()]
        return {"model": self.model, "workbook": str(self.workbook), "base": base, "left_out": sorted(self.left_out),
                "given": [[*cell, stamp] for cell, stamp in self.given.items()]}

    @classmethod
    def restored(cls, item):
        base = item.get("base")
        link = cls(item["model"], item["workbook"],
                   None if base is None else {(name, key): value for name, key, value in base}, item.get("left_out", ()))
        link.given = {(name, key): stamp for name, key, stamp in item.get("given", ())}
        return link


class DesignTables:
    """The design tables of one SOLIDWORKS session.

    `start_bridge` starts SwBridge; it only runs once a table is wanted. `mac_path` turns a Windows path into
    a Mac one. `state` is a private folder with the known tables, `requests` the folders where the guest
    bridge and the launcher leave what the user asked for, `options` returns the user's settings."""

    def __init__(self, start_bridge, mac_path, words, state, requests, options, excel=Excel, session=lambda: True,
                 handlers=None):
        self.start_bridge, self.mac_path, self.words = start_bridge, mac_path, words
        self.handlers = handlers or {}  # other request kinds, such as "print" (drawing_pdf.Printing)
        self.state, self.requests, self.options, self.excel = state, requests, options, excel
        self.session = session
        self.bridge, self.links, self.open_documents = None, {}, None
        self.unsaved, self.messages = None, []
        self.timeouts, self.away_until = 0, 0
        self.wanted = session
        self.answered = self.denied = False  # Excel let us read its window; macOS forbids it
        self.input_seen, self.nudged = 0, False  # the last input known; it has ended and Excel was not asked yet
        self.documents_due = time.monotonic() + 20  # SOLIDWORKS is still starting
        for folder in requests:  # of an earlier session
            for path in folder.glob("*.request") if folder.is_dir() else ():
                path.unlink(missing_ok=True)
        try:
            for item in json.loads((state / "links.json").read_text()):
                link = Link.restored(item)
                if link.workbook.is_file():
                    self.links[link.model.casefold()] = link
        except (OSError, ValueError, KeyError, TypeError):
            pass

    # ------------------------------------------------------------------ the loop

    def run(self, stopped):
        try:
            # SOLIDWORKS does not exit while a reference to it is held: stop once its window has closed.
            self.wanted = lambda: not stopped.is_set() and self.session()
            while not self.rest(stopped) and self.session():
                try:
                    if time.monotonic() < self.away_until:
                        continue
                    self.step()
                    self.timeouts = 0
                except ComError as error:
                    if error.gone:
                        self.timeouts = 0
                        self.disconnect()
                        stopped.wait(3)
                        continue
                    print(f"{time.strftime('%H:%M:%S')} Design table: {error}", flush=True)
                    self.timeouts = self.timeouts + 1 if error.code == "timeout" else 0
                    if self.timeouts >= MOST_TIMEOUTS:
                        # A call that never comes back keeps the bridge, and its references keep SOLIDWORKS open.
                        self.timeouts, self.away_until = 0, time.monotonic() + AFTER_TIMEOUTS
                        self.unsaved = None
                        self.disconnect()
                        print("Design table: SOLIDWORKS was let go", flush=True)
                except (OSError, ValueError, KeyError, TypeError, AttributeError, ExpatError, zipfile.BadZipFile) as error:
                    print(f"Design table: {type(error).__name__}: {error}", flush=True)
        finally:
            self.disconnect()

    def rest(self, stopped):
        """Wait for the next step: half a second, or until the user has entered something while Excel has a
        table open. Returns whether to stop."""
        until = time.monotonic() + 0.5
        tables = [link for link in self.links.values() if link.active and self.excel.has_open(link.workbook)]
        if not tables or not self.live or self.denied or self.excel.idle() is None:
            return stopped.wait(0.5)
        # Values entered while SOLIDWORKS works on the first are taken together anyway. Only a model that is
        # busy for long waits until a series of them ends.
        quiet = PATIENCE if max(link.cost for link in tables) > SLOW else QUIET
        while time.monotonic() < until:
            idle = self.excel.idle()
            last = time.monotonic() - idle
            if last > self.input_seen + 0.03 and idle >= quiet:
                self.input_seen, self.nudged = last, True
                break
            if stopped.wait(TICK):
                return True
        return stopped.is_set()

    def disconnect(self):
        self.excel.stop()
        if self.bridge:
            self.bridge.close()
        self.bridge, self.open_documents = None, None
        for link in self.links.values():
            link.active = False

    @property
    def application(self):
        return self.bridge.application

    def step(self):
        starting = time.monotonic() < self.documents_due and self.open_documents is None
        tables_enabled = self.options().get("enabled", True) is not False
        if not (self.requested() or tables_enabled and (self.unsaved or self.links and not starting)):
            if self.bridge:
                self.disconnect()  # nothing to wait for: SOLIDWORKS is not held for the rest of the session
            return
        if not self.requested() and not self.busy and time.monotonic() < self.documents_due:
            return
        if self.bridge is None:
            self.bridge = self.start_bridge()
            self.bridge.wanted = self.wanted
        if not self.bridge.ready():
            return
        wanted = self.take_requests()
        try:
            tables = []
            for request in wanted:
                kind, _, token = request.partition(" ")
                if kind in self.handlers:
                    arguments = (self.application, kind)
                    if re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", token):
                        arguments += (token,)
                    self.handlers[kind](*arguments)
                else:
                    tables.append(kind)
            if tables_enabled:
                if tables:
                    self.open_active(tables)
                if self.unsaved:
                    self.wait_for_save()
                if self.links:
                    self.find_documents()
                    for link in list(self.links.values()):
                        if link.active:
                            self.follow(link)
                self.nudged = False
        except ComError as error:
            if error.code != "timeout":  # otherwise the bridge is still in that call and cannot answer
                self.bridge.release()
            raise
        except BaseException:
            self.bridge.release()
            raise
        if self.busy:
            self.bridge.release()
        else:
            self.documents_due = max(self.documents_due, time.monotonic() + IDLE)
            self.open_documents = ()  # a model closed and opened again in between counts as opened
            self.bridge.let_go()

    @property
    def busy(self):
        """Whether a table is being followed, or a model waits for its first save."""
        return bool(self.unsaved or any(link.active for link in self.links.values()))

    def requested(self):
        return [path for folder in self.requests if folder.is_dir() for path in sorted(folder.glob("*.request"))]

    def take_requests(self):
        found = []
        for path in self.requested():
            try:
                kind = path.read_text().strip()
            finally:
                path.unlink(missing_ok=True)
            if kind:
                found.append(kind)
        return found

    def save(self):
        self.state.mkdir(parents=True, exist_ok=True)
        write_json(self.state / "links.json", [link.stored() for link in self.links.values()])

    def status(self, link, text):
        """In the status bar of SOLIDWORKS, and for the launcher's list of tables."""
        print(f"Design table: {text.splitlines()[0]}", flush=True)
        self.messages = [item for item in self.messages if item["workbook"] != str(link.workbook)][-40:]
        self.messages.append({"model": self.mac_path(link.model) and str(self.mac_path(link.model)),
                              "workbook": str(link.workbook), "text": text, "time": time.time()})
        self.state.mkdir(parents=True, exist_ok=True)
        write_json(self.state / "status.json", self.messages)
        try:
            self.application.call("Frame").call("SetStatusBarText", text.splitlines()[0])
        except (ComError, AttributeError):
            pass

    def ask(self, text, icon=WARNING, buttons=OK):
        return self.application.call("SendMsgToUser2", text, icon, buttons, timeout=24 * 3600)

    # ------------------------------------------------------------------ Insert and Edit Design Table

    def open_active(self, _):
        document = self.application.get("ActiveDoc")
        if not document or document.call("GetType") not in (PART, ASSEMBLY):
            self.ask(self.words.texts["drawing"], INFORMATION)
            return
        path = document.call("GetPathName")
        if not path:
            # The user saves; the table opens by itself then. Running the Save command from here kept
            # SOLIDWORKS inside that call when the command did not end, and it could not be closed any more.
            self.unsaved = (document.call("GetTitle"), time.monotonic() + 600)
            self.ask(self.words.texts["save_first"], INFORMATION)
            return
        self.open_table(document, path)

    def wait_for_save(self):
        title, until = self.unsaved
        document = self.application.get("ActiveDoc")
        path = document.call("GetPathName") if document else ""
        if path:
            self.unsaved = None
            self.open_table(document, path)
        elif time.monotonic() > until or not document or document.call("GetTitle") != title:
            self.unsaved = None

    def workbook_path(self, model):
        """The workbook of this model, whatever language it was made in; otherwise where to make it."""
        link = self.links.get(model.casefold())
        if link and link.workbook.is_file():
            return link.workbook
        document = self.mac_path(model)
        if document is None or not document.is_file():
            raise ValueError(f"no Mac path for {model}")
        names = [self.words.texts["table"], *(texts_for(language)["table"] for language in TEXTS)]
        for name in names:
            path = document.with_name(f"{document.stem} - {name}.xlsx")
            if path.is_file():
                return path
        return document.with_name(f"{document.stem} - {names[0]}.xlsx")

    def open_table(self, document, path):
        workbook = self.workbook_path(path)
        link = self.links.get(path.casefold())
        if link is None or link.workbook != workbook:
            link = self.links[path.casefold()] = Link(path, workbook)
        model = Model(document, self.words)
        if not workbook.is_file():
            embedded = embedded_workbook(self.mac_path(path))
            xlsx.write_file(workbook, converted_table(embedded, model, self.words) if embedded
                            else new_table(model, self.words))
            link.base = None
            # A table the model itself holds never knows better than the model.
            self.reconcile(link, model, prefer="model")
        else:
            if not link.active:
                self.forget_lost(link)
            self.reconcile(link, model, prefer=None)
        link.active = True
        self.save()
        self.excel.open(link.workbook)

    # ------------------------------------------------------------------ following a table

    def find_documents(self):
        if time.monotonic() < self.documents_due:
            return
        self.documents_due = time.monotonic() + 2
        application = self.application
        active = application.get("ActiveDoc")
        now = (application.call("GetDocumentCount"), active.call("GetPathName") if active else "")
        if now == self.open_documents:
            return
        self.open_documents = now
        for link in self.links.values():
            document = application.call("GetOpenDocumentByName", link.model)
            if document and not link.active and link.workbook.is_file():
                self.forget_lost(link)
                self.reconcile(link, Model(document, self.words), prefer=None)
                link.active = True
                self.save()
            elif not document:
                link.active = False

    def follow(self, link):
        stamp = link.stamp()
        if stamp is None:
            return  # Excel replaces the file when it saves; a deleted one is simply no longer followed
        changed, view, discarded = stamp != link.seen, None, False
        if changed:
            time.sleep(0.3)
            if link.stamp() != stamp:
                return  # still being written
        elif self.live:
            if self.nudged or time.monotonic() >= link.look_due:
                view = self.look(link)
                if link.stamp() != stamp:
                    return  # saved meanwhile: the file is read next time
                if view.state == "unsaved" and view != link.draft:
                    link.draft = view
                    if not self.nudged:
                        return  # the user may still be at it: take it once two looks agree
                discarded = link.ahead and view.state in ("saved", "closed")
                if view.state != "unsaved":
                    view = None
            if link.ahead and not (view or discarded):
                return  # the window is ahead of the file and cannot be seen now
        edited = changed or view is not None and view != link.applied
        if not (edited or discarded) and (not self.reverse or time.monotonic() < link.due):
            return
        document = self.application.call("GetOpenDocumentByName", link.model)
        if not document:
            link.active = False
            return
        started = time.monotonic()
        model = Model(document, self.words)
        if discarded:  # closed without saving what the model already has: the user says which side is right
            self.reconcile(link, model, prefer=None)
        else:
            if changed:
                link.forget_window()
            if edited:
                link.sent.clear()
                link.applied = view
            count = self.exchange(link, model, apply=edited, view=view)
            link.ahead = view is not None and (link.ahead or count > 0)
            if count:
                link.cost = time.monotonic() - started
                idle = self.excel.idle()
                print(f"Design table: SOLIDWORKS took {link.cost:.2f} s"
                      + ("" if idle is None else f", {idle:.2f} s after the last key or click"), flush=True)
        # Reading costs SOLIDWORKS time: a large table is read less often.
        link.pause = min(30, max(2, 12 * (time.monotonic() - started)))
        link.due = time.monotonic() + link.pause

    def look(self, link):
        """The Excel window of the workbook as a View; "closed" when Excel does not have it open."""
        started, due = time.monotonic(), link.look_due
        link.look_due = started + (LOOK_BLIND if self.excel.idle() is None else LOOK)
        if not self.excel.has_open(link.workbook):
            return View("closed")
        stamp = link.stamp()
        if link.area is None or link.area[0] != stamp:
            sheet = Table(link.workbook.read_bytes(), self.words).sheet
            rows, columns = (max((cell[index] for cell in sheet.cells), default=1) + MARGIN[index] for index in (0, 1))
            link.area = stamp, sheet.name, f"A1:{xlsx.reference(rows, columns)}" if rows * columns <= MOST_CELLS else None
        _, sheet, area = link.area
        view = self.excel.view(link.workbook, sheet, area, patient=not self.answered,
                               in_front=self.nudged and started < due) if area else View("unreadable")
        if view.state in ("saved", "unsaved"):
            self.answered, self.denied = True, False
            if view.state == "unsaved" and view != link.draft:
                print(f"Design table: Excel read in {time.monotonic() - started:.2f} s", flush=True)
        elif view.state == "away":
            link.look_due = due
        elif view.state != "closed":  # a cell is being typed into, a dialog is open, or macOS forbids it
            link.look_due = time.monotonic() + LOOK_AGAIN
            if view.state == "denied" and not self.denied:
                self.denied = True
                self.status(link, self.words.texts["locked"])
        return view

    @property
    def live(self):
        return self.options().get("live", True) is not False

    @property
    def reverse(self):
        return self.options().get("update_table", True) is not False

    def reconcile(self, link, model, prefer):
        """Bring both sides together when a table is opened, or closed without saving."""
        link.sent.clear()
        link.forget_window()
        table, cells, _ = self.compare(link, model)
        values = model.read(table.columns.values())
        to_model, _ = merge(cells, values, link.base or {}, model.configurations, True)
        missing = [name for name in table.rows if name not in model.configurations]
        if prefer is None and link.base is None and (to_model or missing):
            count = len(to_model) + len(missing)
            answer = self.ask(self.words.texts["choose"].format(count=count), QUESTION, YES_NO)
            prefer = "table" if answer == HIT_YES else "model"
        elif prefer is None and to_model:
            answer = self.ask(self.words.texts["choose"].format(count=len(to_model)), QUESTION, YES_NO)
            prefer = "table" if answer == HIT_YES else "model"
        if prefer == "model":
            # As if the table had never been touched: everything that differs now comes from the model.
            link.base = {cell: value for cell, (_, value) in cells.items()}
        elif link.base is None:
            link.base = {}
        self.exchange(link, model, apply=prefer != "model", fill=True)

    def model_stamp(self, link):
        try:
            return self.mac_path(link.model).stat().st_mtime_ns
        except (OSError, AttributeError):
            return None

    def forget_lost(self, link):
        """The model is open again. What the table gave it is gone if its file was not saved since: both sides
        no longer agree on that, and taking the model's old value for a change would undo the user's table."""
        stamp = self.model_stamp(link)
        for cell, given in link.given.items():
            if given == stamp:
                (link.base or {}).pop(cell, None)
        link.given = {}

    def compare(self, link, model, view=None):
        """(table, {cell: (column, value)}, [(configuration, column, reason)] for cells that make no sense).

        Of a `view` only cells that hold something sensible count: the user may still be working on the rest."""
        if view is None:
            link.seen = link.stamp()
        table = Table(link.workbook.read_bytes(), self.words, view)
        cells, problems = {}, []
        for name in table.rows:
            for number, column in table.columns.items():
                if view and table.raw(name, number) is None:
                    continue
                try:
                    cells[name, column.key] = (column, interpret(column, table.raw(name, number), self.words))
                except ValueError as error:
                    if view is None:
                        problems.append((name, column, str(error)))
        return table, cells, problems

    def exchange(self, link, model, apply, fill=False, view=None):
        """One round in both directions; `apply` sends the table to the model, `fill` forces the way back.
        Returns how many changes the model got."""
        table, cells, problems = self.compare(link, model, view)
        if view and not (table.rows and table.columns):
            return 0  # the table is being moved to another place of the sheet
        known = {cell[0] for cell in link.base or {}}
        columns = list(table.columns.values())
        numbers = {column.key: number for number, column in table.columns.items()}
        # What the model gave the window is no edit of the user there; `link.base` keeps what the file agreed on.
        base = (link.base or {}) | (link.window if view else {})
        quick = bool(view and apply)
        marks = [time.monotonic()]
        # An edit in the window needs only the columns it is in; the rest is read after the rebuild.
        values = model.read([column for column in columns if any(
            (name, column.key) in cells and (name, column.key) in base
            and not same(column, cells[name, column.key][1], base[name, column.key])
            for name in table.rows)] if quick else columns)
        reverse = self.reverse or fill
        count = 0
        if apply:
            count = self.apply(link, model, table, cells, values, known, problems, base, reverse, view, marks)
            if quick and not count:
                return 0  # both sides agree on it; the next regular round reads the whole model
            if count:
                values = model.read(columns)
                marks.append(time.monotonic())
                print("Design table: read, write, rebuild, read again: "
                      + ", ".join(f"{end - start:.2f}" for start, end in zip(marks, marks[1:])) + " s", flush=True)
                model.configurations = model.document.call("GetConfigurationNames") or []
            if view is None:
                problems += [("", column, model.trouble[column.key]) for column in columns
                             if column.key in model.trouble]
        _, to_table = merge(cells, values, base, model.configurations, reverse)
        outgoing = self.outgoing(link, model, table, values, to_table, known, reverse, view)
        agreed = {cell: value for cell, (column, value) in cells.items()
                  if cell in values and same(column, value, values[cell][1])}
        before = dict(link.base or {})
        if view:
            from_model = {cell: value for cell, value in agreed.items() if cell not in link.lived}
            link.window |= from_model
            agreed = {cell: value for cell, value in agreed.items() if cell not in from_model}
        link.base = {cell: value for cell, value in before.items()
                     if cell[0] in table.rows or cell[0] in model.configurations} | agreed
        if count:
            self.status(link, self.words.texts["applied"].format(count=count))
        if outgoing:
            if self.send(link, table, outgoing, view) and view:
                fixed = {cell for cell in to_table if table.fixed(cell[0], numbers[cell[1]])}
                link.window |= {cell: value for cell, value in to_table.items() if cell not in fixed}
        if apply and view is None:
            self.report(link, problems)
        elif problems:  # no message box while the user is in Excel; saving brings it
            self.status(link, self.problem_lines(problems)[0])
        if link.base != before:
            self.save()
        return count

    def apply(self, link, model, table, cells, values, known, problems, base, reverse, view=None, marks=None):
        """The table's changes, as one step of Undo. Returns how many there were.

        Of a `view` only cells the user changed since both sides agreed are taken, and no new rows: a name
        that is still being corrected would leave a configuration behind."""
        fresh = [name for name in table.rows if name not in model.configurations and not (reverse and name in known)]
        to_model, _ = merge(cells, values, base, model.configurations, reverse or view is not None)
        if view:
            fresh = []
            to_model = {cell: value for cell, value in to_model.items() if cell in base}
        # A property written as an expression, such as "SW-Mass@...", already is what the cell says.
        changes = {cell: (cells[cell][0], value) for cell, value in to_model.items()
                   if model.expressions.get(cell) != value}
        if not (fresh or changes):
            return 0
        kinds = {column.kind: number for number, column in table.columns.items()}
        marks = [] if marks is None else marks  # the times at which each stage ends
        marks.append(time.monotonic())
        try:
            model.extension.call("StartRecordingUndoObject")
            recording = True
        except ComError:
            recording = False
        try:
            for name in fresh:
                parent, description = (as_text(table.raw(name, kinds[kind])) if kind in kinds else ""
                                       for kind in ("PARENT", "DESCRIPTION"))
                if not model.attempt(model.add, name, parent, description or name):
                    problems.append((name, Column("", "", ""), "rejected"))
                    continue
                for number, column in table.columns.items():
                    cell = (name, column.key)
                    if cell not in cells or column.kind == "PARENT" or column.key in model.trouble:
                        continue
                    if column.kind == "STATE" or as_text(table.raw(name, number)):
                        changes[cell] = cells[cell]
                    else:  # left blank: the new configuration fills it in
                        link.base = (link.base or {}) | {cell: cells[cell][1]}
            problems += model.write(changes)
            if view:
                link.lived |= set(changes)
            stamp = self.model_stamp(link)
            link.given |= {cell: stamp for cell in {*changes, *((name, column.key) for name in fresh
                                                                for column in table.columns.values())}}
            marks.append(time.monotonic())
            model.document.call("EditRebuild3")
            marks.append(time.monotonic())
        finally:
            if recording:
                try:
                    model.extension.call("FinishRecordingUndoObject2", self.words.texts["undo"], False)
                except ComError as error:
                    if error.gone:
                        raise
        return len(fresh) + len(changes)

    def outgoing(self, link, model, table, values, to_table, known, reverse, view=None):
        """The cells to set in the workbook."""
        numbers = {column.key: number for number, column in table.columns.items()}
        sheet, changes = table.sheet.name, []

        def put(row, number, value):
            changes.append(Change(sheet, row, number, cell_value(value)))

        for (name, key), value in to_table.items():
            if reverse and not table.fixed(name, numbers[key]):
                put(table.rows[name], numbers[key], value)
        rows = dict(table.rows)
        if reverse and link.base is not None:
            gone = [name for name in table.rows if name in known and name not in model.configurations]
            new = [name for name in model.configurations if name not in table.rows and name not in link.left_out]
            removed = {name for name in new if name in known}
            link.left_out = (link.left_out | removed) & set(model.configurations) - set(table.rows)
            new = [name for name in new if name not in removed]
            if len(gone) == len(new) == 1:  # renamed
                rows[new[0]] = table.rows[gone[0]]
                put(rows[new[0]], table.first, new[0])
                gone = new = []
            for name in gone:
                for row, column in sorted(table.sheet.cells):
                    if row == table.rows[name] and (row, column) not in table.sheet.formulas:
                        put(row, column, None)
            for offset, name in enumerate(new):
                rows[name] = table.next_row() + offset
                put(rows[name], table.first, name)
                for key, number in numbers.items():
                    if (name, key) in values:
                        put(rows[name], number, values[name, key][1])
        number = table.next_column()
        present = set(numbers)
        for header, mark in () if view else table.wanted():
            column = parse_header(header, self.words)
            if column and column.key not in present:
                found = model.read([column])
                if column.key not in model.trouble:
                    present.add(column.key)
                    put(table.header_row, number, header)
                    for name, row in rows.items():
                        if (name, column.key) in found:
                            put(row, number, found[name, column.key][1])
                    number += 1
            changes.append(mark)
        return [change for change in changes if link.sent.get(change[:3], self) != change.value]

    def send(self, link, table, changes, view=None):
        if self.excel.has_open(link.workbook) and self.excel.running():
            done = self.excel.write(link.workbook, changes)
        elif view:
            return False  # closed meanwhile: these places belong to the window, not to the file
        else:
            new_column = table.next_column()
            for change in changes:
                table.book.sheet(change.sheet).set(change.row, change.column, change.value, beside=change.column >= new_column)
            xlsx.write_file(link.workbook, table.book.data())
            done = True
        # What was sent and not yet saved in Excel must not be sent again, refused or not.
        link.sent.update({change[:3]: change.value for change in changes})
        self.status(link, self.words.texts["updated"].format(count=len(changes)) if done else self.words.texts["locked"])
        return done

    def problem_lines(self, problems):
        key = sorted({(name, column.header, reason) for name, column, reason in problems})
        return [" · ".join(part for part in (name, header, self.words.texts[reason]) if part) for name, header, reason in key]

    def report(self, link, problems):
        """Tell the user which cells did not reach the model, once for the same cells."""
        key = sorted({(name, column.header, reason) for name, column, reason in problems})
        if key and key != link.reported:
            lines = self.problem_lines(problems)
            text = "\n".join([self.words.texts["problems"], "", *lines[:15], *(["…"] if len(lines) > 15 else [])])
            self.status(link, text)
            self.ask(text)
        link.reported = key


def mac_path(prefix):
    """A function that finds the Mac file of a Windows path, through the drives of this prefix."""

    def convert(path):
        match = re.match(r"([A-Za-z]):[\\/](.*)", path or "")
        if not match:
            return None
        try:
            base = (prefix / f"dosdevices/{match[1].lower()}:").resolve(strict=True)
        except OSError:
            return None
        return base.joinpath(*(part for part in re.split(r"[\\/]", match[2]) if part))

    return convert


def serve(wine, guest, env, prefix, words, state, requests, options, session=lambda: True, handlers=None):
    """Follow design tables in a thread while `session()` holds; returns the function that ends it."""

    def start_bridge():
        return Bridge([str(wine), guest], env, prefix / "drive_c")

    tables = DesignTables(start_bridge, mac_path(prefix), words, state, requests, options, session=session,
                          handlers=handlers)
    stopped = Event()
    worker = Thread(target=tables.run, args=(stopped,), daemon=True, name="design tables")
    worker.start()

    def stop():
        stopped.set()
        worker.join(30)

    return stop


def settings(path):
    """Reads "design_tables" of the launcher's configuration again whenever the file changes."""
    last, value = None, {}

    def read():
        nonlocal last, value
        try:
            stamp = path.stat().st_mtime_ns
            if stamp != last:
                found = json.loads(path.read_text()).get("design_tables")
                last, value = stamp, found if isinstance(found, dict) else {}
        except (OSError, ValueError, AttributeError):
            pass
        return value

    return read
