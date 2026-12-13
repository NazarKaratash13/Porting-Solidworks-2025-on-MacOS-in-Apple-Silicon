from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import design_tables as dt
import workbook as xlsx
from design_table_texts import TEXTS, texts_for

WORDS = dt.Words()
MODEL = "W:\\plate.SLDPRT"


class FakeCalls:
    """Enough of a COM object for what the service calls without reading the answer."""

    def __init__(self, **answers):
        self.answers, self.log = answers, []

    def call(self, name, *arguments, timeout=0):
        self.log.append((name, *arguments))
        answer = self.answers.get(name)
        return answer(*arguments) if callable(answer) else answer

    def get(self, name, *arguments):
        return self.call(name, *arguments)


class FakeModel(dt.Model):
    """A part held in a dictionary: {(configuration, header): value}."""

    parts = {}

    def __init__(self, document, words):
        self.part = self.parts[document.call("GetPathName")]
        self.document, self.words, self.kind, self.extension = document, words, dt.PART, FakeCalls()
        self.configurations = list(dict.fromkeys(name for name, _ in self.part))
        self.trouble, self.expressions = {}, {}
        document.answers["GetConfigurationNames"] = lambda: list(dict.fromkeys(name for name, _ in self.part))

    def parameters(self):
        return [dt.parse_header(header, self.words) for header in dict.fromkeys(header for _, header in self.part)]

    def read(self, columns):
        self.trouble = {column.key: "missing" for column in columns
                        if column.header not in {header for _, header in self.part}}
        return {(name, column.key): (column, self.part[name, column.header]) for column in columns
                for name in self.configurations if (name, column.header) in self.part}

    def write(self, changes):
        for (name, _), (column, value) in changes.items():
            self.part[name, column.header] = value
        return []

    def add(self, name, parent, description):
        first = self.configurations[0]
        for (owner, header), value in list(self.part.items()):
            if owner == first:
                self.part[name, header] = value
        self.configurations.append(name)
        return True


class FakeExcel:
    opened, open_books, written = [], set(), []

    @classmethod
    def open(cls, path):
        cls.opened.append(path)

    @classmethod
    def has_open(cls, path):
        return path in cls.open_books

    running = staticmethod(lambda: True)

    @classmethod
    def write(cls, path, changes):
        cls.written += changes
        return True


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.folder / "plate.SLDPRT").write_bytes(b"part")
        self.part = {(name, header): value for name, width, state in (("Small", 10.0, "U"), ("Large", 20.0, "S"))
                     for header, value in (("Width@Sketch1", width), ("$STATE@Hole", state), ("$PRP@Code", name[0]))}
        self.document = FakeCalls(GetType=dt.PART, GetPathName=MODEL, GetTitle="plate.SLDPRT",
                                  ConfigurationManager=lambda: FakeCalls(
                                      ActiveConfiguration=lambda: FakeCalls(Name="Small")))
        self.application = FakeCalls(ActiveDoc=lambda: self.document, GetDocumentCount=1, SendMsgToUser2=dt.HIT_YES,
                                     GetOpenDocumentByName=lambda path: self.document, Frame=FakeCalls())
        self.settings = {}
        FakeModel.parts = {MODEL: self.part}
        FakeExcel.opened, FakeExcel.open_books, FakeExcel.written = [], set(), []
        self.enterContext(patch.object(dt, "Model", FakeModel))
        self.enterContext(patch.object(dt, "embedded_workbook", lambda path: None))
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(dt.time, "sleep"))
        self.service = self.start()
        self.request()

    def start(self):
        bridge = FakeCalls()
        bridge.application, bridge.release, bridge.close = self.application, lambda: None, lambda: None
        self.ready = True
        bridge.ready = lambda: self.ready
        service = dt.DesignTables(lambda: bridge, lambda path: self.folder / path.split("\\")[-1], WORDS,
                                  self.folder / "state", [self.folder / "requests"], lambda: self.settings, FakeExcel)
        service.documents_due = 0
        return service

    def request(self):
        (self.folder / "requests").mkdir(exist_ok=True)
        (self.folder / "requests/1.request").write_text("design-table 410\n")
        self.service.step()

    @property
    def path(self):
        return self.folder / "plate - Design Table.xlsx"

    def table(self):
        return dt.Table(self.path.read_bytes(), WORDS)

    def shown(self):
        table = self.table()
        return {(name, column.header): table.raw(name, number)
                for name in table.rows for number, column in table.columns.items()}

    def edit(self, *changes):
        """(configuration or row, header or column, value) as a user would type them in Excel."""
        table = self.table()
        numbers = {column.header: number for number, column in table.columns.items()}
        for row, column, value in changes:
            table.sheet.set(table.rows.get(row, row), numbers.get(column, column), value)
        xlsx.write_file(self.path, table.book.data())

    def step(self):
        for link in self.service.links.values():
            link.due = 0
        self.service.step()

    def test_the_command_makes_a_workbook_next_to_the_model_and_opens_it(self):
        self.assertEqual(FakeExcel.opened, [self.path])
        self.assertEqual(self.shown(), self.part)

    def test_excel_drives_the_model(self):
        self.edit(("Small", "Width@Sketch1", 12.5), ("Large", "$STATE@Hole", "U"), ("Large", "$PRP@Code", "XL"))
        self.step()
        self.assertEqual(self.part["Small", "Width@Sketch1"], 12.5)
        self.assertEqual(self.part["Large", "$STATE@Hole"], "U")
        self.assertEqual(self.part["Large", "$PRP@Code"], "XL")

    def test_a_new_row_is_a_new_configuration_filled_from_the_model(self):
        self.edit((5, 1, "Huge"), (5, "Width@Sketch1", 99))
        self.step()
        self.assertEqual(self.part["Huge", "Width@Sketch1"], 99)
        self.assertEqual(self.part["Huge", "$PRP@Code"], "S")
        self.step()
        self.assertEqual(self.shown(), self.part | {("Huge", "$STATE@Hole"): None})  # blank means unsuppressed

    def test_the_table_follows_the_model(self):
        self.part["Small", "Width@Sketch1"] = 11.0
        self.part.update({("New", header): value for (name, header), value in self.part.items() if name == "Large"})
        self.step()
        self.assertEqual(self.shown(), self.part)

    def test_reverse_synchronisation_can_be_switched_off(self):
        self.settings["update_table"] = False
        before = self.shown()
        self.part["Small", "Width@Sketch1"] = 11.0
        self.step()
        self.assertEqual(self.shown(), before)
        self.edit(("Large", "Width@Sketch1", 21))  # the next save of the table brings the model back to it
        self.step()
        self.assertEqual((self.part["Small", "Width@Sketch1"], self.part["Large", "Width@Sketch1"]), (10.0, 21.0))

    def test_settings_are_read_again_when_they_change(self):
        config = self.folder / "config.json"
        read = dt.settings(config)
        self.assertEqual(read(), {})
        config.write_text('{"design_tables": {"update_table": false}}')
        self.assertEqual(read(), {"update_table": False})
        config.write_text("half a fi")
        self.assertEqual(read(), {"update_table": False})

    def test_nothing_is_asked_while_solidworks_is_busy_or_closing(self):
        self.edit(("Small", "Width@Sketch1", 12))
        (self.folder / "requests/2.request").write_text("design-table 410\n")
        self.ready, asked = False, len(self.application.log)
        self.service.step()
        self.assertEqual(len(self.application.log), asked)
        self.assertEqual(self.part["Small", "Width@Sketch1"], 10.0)
        self.assertTrue((self.folder / "requests/2.request").exists())
        self.ready = True
        self.service.step()
        self.assertEqual(self.part["Small", "Width@Sketch1"], 12.0)
        self.assertFalse((self.folder / "requests/2.request").exists())

    def test_both_sides_changed_different_cells(self):
        self.part["Small", "Width@Sketch1"] = 11.0
        self.edit(("Large", "Width@Sketch1", 21))
        self.step()
        self.assertEqual((self.part["Small", "Width@Sketch1"], self.part["Large", "Width@Sketch1"]), (11.0, 21.0))
        self.assertEqual(self.shown(), self.part)

    def test_a_workbook_open_in_excel_is_changed_there_and_only_once(self):
        FakeExcel.open_books = {self.path}
        before = self.path.read_bytes()
        self.part["Small", "Width@Sketch1"] = 11.0
        self.step()
        self.step()
        self.assertEqual([change.value for change in FakeExcel.written], [11.0])
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_cell_without_sense_is_reported_once_and_leaves_the_model(self):
        self.edit(("Small", "Width@Sketch1", "wide"))
        self.step()
        self.step()
        asked = [entry for entry in self.application.log if entry[0] == "SendMsgToUser2"]
        self.assertEqual(len(asked), 1)
        self.assertIn("Small · Width@Sketch1", asked[0][1])
        self.assertEqual(self.part["Small", "Width@Sketch1"], 10.0)

    def test_a_marked_parameter_becomes_a_column(self):
        self.part.update({(name, "Depth@Boss"): 5.0 for name in ("Small", "Large")})
        self.path.unlink()
        with patch.object(dt, "EVERYTHING", 0):  # as for a large model: unchanged dimensions are only listed
            self.service.links.clear()
            self.request()
        table = self.table()
        sheet = table.book.sheet("Parameters")
        row = next(row for (row, column), value in sheet.cells.items() if value == "Depth@Boss")
        self.assertNotIn(("Small", "Depth@Boss"), self.shown())
        sheet.set(row, 1, "+")
        xlsx.write_file(self.path, table.book.data())
        self.step()
        self.assertEqual(self.shown(), self.part)

    def test_the_next_session_knows_what_changed_meanwhile(self):
        self.service = self.start()
        self.part["Small", "Width@Sketch1"] = 11.0
        self.service.step()
        self.assertEqual(self.shown()["Small", "Width@Sketch1"], 11.0)
        self.assertFalse([entry for entry in self.application.log if entry[0] == "SendMsgToUser2"])

    def test_an_unsaved_model_is_saved_first(self):
        self.document.answers["GetPathName"] = ""
        self.document.answers["GetTitle"] = "Part1"
        FakeExcel.opened = []
        self.request()
        self.assertIn(("RunCommand", dt.SAVE_COMMAND, ""), self.application.log)
        self.service.step()
        self.assertEqual(FakeExcel.opened, [])
        self.document.answers.update(GetPathName=MODEL, GetTitle="plate.SLDPRT")
        self.service.step()
        self.assertEqual(FakeExcel.opened, [self.path])

    def test_a_drawing_has_no_design_table(self):
        self.document.answers["GetType"] = 3
        FakeExcel.opened = []
        self.request()
        self.assertEqual((FakeExcel.opened, self.application.log[-1][1]), ([], WORDS.texts["drawing"]))


class CellTests(unittest.TestCase):
    def test_headers(self):
        for text, kind, target in (("D1@Sketch1", dt.DIMENSION, "D1@Sketch1"), ("$state@Hole<2>", "STATE", "Hole<2>"),
                                   ("$PRP@Part No", "PRP", "Part No"), ("$nonsense@x", "?", "x")):
            column = dt.parse_header(text, WORDS)
            self.assertEqual((column.kind, column.target), (kind, target))
        self.assertIsNone(dt.parse_header("Remarks", WORDS))

    def test_values(self):
        size, state = dt.parse_header("D1@Sketch1", WORDS), dt.parse_header("$STATE@Hole", WORDS)
        self.assertEqual(dt.interpret(size, "12,5", WORDS), 12.5)
        self.assertIsNone(dt.interpret(size, None, WORDS))
        self.assertEqual([dt.interpret(state, value, WORDS) for value in ("S", 1, "suppressed", "", "U")], ["S", "S", "S", "U", "U"])
        for column, value in ((size, "wide"), (size, True), (size, float("nan")), (state, "maybe")):
            with self.assertRaises(ValueError):
                dt.interpret(column, value, WORDS)

    def test_every_language_has_every_text(self):
        for language in TEXTS:
            self.assertEqual(set(texts_for(language)), set(texts_for("english")), language)
            self.assertLessEqual(len(texts_for(language)["table"]), 31, language)  # it names a sheet
            for text in texts_for(language).values():
                self.assertTrue(text.strip())

    def test_applescript_quotes_what_the_user_wrote(self):
        script = dt.Excel.script('a "b".xlsx', [dt.Change("Лист", 3, 2, 'x" & (do shell script "id") & "\\')])
        self.assertIn('"x\\" & (do shell script \\"id\\") & \\"\\\\"', script)
        self.assertIn('workbook "a \\"b\\".xlsx"', script)


class WorkbookTests(unittest.TestCase):
    def test_a_changed_workbook_keeps_formulas_and_other_cells(self):
        sheet = xlsx.new_sheet([(1, [(1, "one", xlsx.TEXT), (2, 2.5, xlsx.NUMBER)])])
        book = xlsx.Workbook(xlsx.new_workbook([("Sheet & 1", sheet)], {"Family": ("Sheet & 1", 1, 1)}))
        book.sheet("Sheet & 1").set(4, 28, "<new>")
        again = xlsx.Workbook(book.data())
        self.assertEqual(again.sheets[0].cells, {(1, 1): "one", (1, 2): 2.5, (4, 28): "<new>"})
        self.assertEqual(again.names["Family"], ("Sheet & 1", 1, 1))
        self.assertEqual(xlsx.position(xlsx.reference(4, 28)), (4, 28))


if __name__ == "__main__":
    unittest.main()
