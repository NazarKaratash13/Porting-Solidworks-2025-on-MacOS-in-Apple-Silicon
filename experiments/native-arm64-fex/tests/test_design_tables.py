import itertools
from pathlib import Path
import sys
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
    opened, open_books, written, window, looks = [], set(), [], dt.View("saved"), 0

    @classmethod
    def open(cls, path):
        cls.opened.append(path)

    @classmethod
    def has_open(cls, path):
        return path in cls.open_books

    running = staticmethod(lambda: True)
    stop = staticmethod(lambda: None)
    since, front = None, True

    @classmethod
    def idle(cls):
        return cls.since

    @classmethod
    def view(cls, path, sheet, area, patient=False, in_front=False):
        if in_front and not cls.front:
            return dt.View("away")
        cls.looks += 1
        return cls.window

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
        FakeExcel.window, FakeExcel.looks = dt.View("saved"), 0
        FakeExcel.since, FakeExcel.front = None, True
        self.enterContext(patch.object(dt, "Model", FakeModel))
        self.enterContext(patch.object(dt, "embedded_workbook", lambda path: None))
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(dt.time, "sleep"))
        self.service = self.start()
        self.request()

    def start(self):
        bridge = FakeCalls()
        bridge.application, bridge.release, bridge.close = self.application, lambda: None, lambda: self.held.append("closed")
        bridge.let_go, self.held = lambda: self.held.append("let go"), []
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
            link.due = link.look_due = 0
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

    def type(self, *changes):
        """Changes in the Excel window that are not saved: `edit` without the file. Cells as Excel gives them."""
        table = self.table()
        if FakeExcel.window.cells:
            table.sheet.cells = dict(FakeExcel.window.cells)
        numbers = {column.header: number for number, column in table.columns.items()}
        for row, column, value in changes:
            cell = table.rows.get(row, row), numbers.get(column, column)
            table.sheet.cells[cell] = value
            if value is None:
                del table.sheet.cells[cell]
        FakeExcel.open_books = {self.path}
        FakeExcel.window = dt.View("unsaved", {cell: dt.as_text(value) for cell, value in table.sheet.cells.items()})

    def steps(self):
        self.step()  # sees the edit
        self.step()  # sees that it stayed

    def asked(self):
        return [entry[1] for entry in self.application.log if entry[0] == "SendMsgToUser2"]

    def test_an_edit_reaches_the_model_before_the_workbook_is_saved(self):
        before = self.path.read_bytes()
        self.type(("Small", "Width@Sketch1", 12.5), ("Large", "$STATE@Hole", "U"))
        self.step()
        self.assertEqual(self.part["Small", "Width@Sketch1"], 10.0)  # perhaps still being changed
        self.step()
        self.assertEqual((self.part["Small", "Width@Sketch1"], self.part["Large", "$STATE@Hole"]), (12.5, "U"))
        self.step()
        self.assertEqual((self.path.read_bytes(), FakeExcel.written, self.asked()), (before, [], []))
        self.assertEqual(sum(entry[0] == "EditRebuild3" for entry in self.document.log), 1)

    def input(self, seconds=0.2):
        """A key was pressed this long ago; returns whether the service looks at once."""
        FakeExcel.since, self.service.input_seen = seconds, 0
        self.service.nudged = False
        stopped = FakeCalls()
        stopped.wait, stopped.is_set = lambda timeout: False, lambda: False
        with patch.object(dt.time, "monotonic", side_effect=itertools.count(1000, 0.1).__next__):
            self.service.rest(stopped)
        return self.service.nudged

    def test_an_edit_is_taken_at_once_after_input(self):
        self.type(("Small", "Width@Sketch1", 12.5))
        self.assertTrue(self.input())
        for link in self.service.links.values():
            link.look_due = float("inf")
        self.service.step()
        self.assertEqual((self.part["Small", "Width@Sketch1"], FakeExcel.looks), (12.5, 1))
        self.service.step()  # nothing pressed since: Excel is left alone
        self.assertEqual(FakeExcel.looks, 1)

    def test_input_in_another_program_leaves_excel_alone_until_the_next_regular_look(self):
        self.type(("Small", "Width@Sketch1", 12.5))
        self.input()
        self.service.step()
        self.type(("Small", "Width@Sketch1", 13))
        FakeExcel.front, looks = False, FakeExcel.looks
        self.input()
        link = next(iter(self.service.links.values()))
        link.look_due = float("inf")
        self.service.step()
        self.assertEqual((FakeExcel.looks, link.ahead, link.look_due), (looks, True, float("inf")))
        self.assertEqual((self.part["Small", "Width@Sketch1"], self.asked()), (12.5, []))
        link.look_due = 0
        self.input()
        self.service.step()
        self.assertEqual(self.part["Small", "Width@Sketch1"], 13.0)

    def test_an_edit_reads_only_its_column_before_the_model_changes(self):
        asked, read = [], FakeModel.read

        def note(model, columns):
            asked.append([column.header for column in columns])
            return read(model, columns)

        self.type(("Small", "Width@Sketch1", 12.5))
        self.input()
        with patch.object(FakeModel, "read", note):
            self.service.step()
        every = [column.header for column in self.table().columns.values()]
        self.assertEqual(asked, [["Width@Sketch1"], every])
        self.assertEqual(self.part["Small", "Width@Sketch1"], 12.5)

    def test_only_new_input_that_has_ended_asks_excel(self):
        FakeExcel.open_books = {self.path}
        self.assertFalse(self.input(seconds=0.05))  # still typing
        self.assertTrue(self.input())
        link = next(iter(self.service.links.values()))
        link.cost = 2.5
        self.assertTrue(self.input())
        link.cost = 20
        self.assertFalse(self.input(seconds=1))  # a very slow model waits for the end of a series
        self.assertTrue(self.input(seconds=3.1))
        FakeExcel.open_books = set()
        self.assertFalse(self.input())

    def test_saving_afterwards_changes_nothing_more(self):
        self.type(("Small", "Width@Sketch1", 12.5))
        self.steps()
        self.edit(("Small", "Width@Sketch1", 12.5))
        FakeExcel.window = dt.View("saved")
        self.steps()
        FakeExcel.open_books = set()
        self.steps()
        self.assertEqual((self.part["Small", "Width@Sketch1"], self.asked()), (12.5, []))
        self.assertEqual(sum(entry[0] == "EditRebuild3" for entry in self.document.log), 1)

    def test_closing_without_saving_asks_which_side_is_right(self):
        for answer, width in ((dt.HIT_YES, 10.0), (7, 12.5)):
            with self.subTest(answer=answer):
                self.application.answers["SendMsgToUser2"] = answer
                self.application.log.clear()
                self.type(("Small", "Width@Sketch1", 12.5))
                self.steps()
                FakeExcel.open_books, FakeExcel.window = set(), dt.View("saved")
                self.steps()
                self.steps()
                self.assertEqual(len(self.asked()), 1)
                self.assertEqual(self.part["Small", "Width@Sketch1"], width)
                self.assertEqual(self.shown(), self.part)

    def test_what_is_not_finished_waits_for_the_save(self):
        before, configurations = dict(self.part), list(self.part)
        self.type(("Small", "Width@Sketch1", "wide"), ("Large", "Width@Sketch1", None), ("Large", "$STATE@Hole", None),
                  (5, 1, "Hug"), (5, "Width@Sketch1", 99))
        self.steps()
        self.step()
        self.assertEqual((self.part, list(self.part)), (before, configurations))
        self.assertEqual((FakeExcel.written, self.asked()), ([], []))

    def test_a_row_moved_in_the_window_is_found_by_its_name(self):
        table = self.table()
        cells = {(row + (row > table.header_row), column): value for (row, column), value in table.sheet.cells.items()}
        cells[table.rows["Small"] + 1, 2] = "12.5"
        FakeExcel.open_books, FakeExcel.window = {self.path}, dt.View("unsaved", cells)
        self.steps()
        self.assertEqual((self.part["Small", "Width@Sketch1"], self.part["Large", "Width@Sketch1"]), (12.5, 20.0))
        self.part["Large", "Width@Sketch1"] = 21.0
        self.step()
        self.assertEqual(FakeExcel.written, [dt.Change(table.sheet.name, table.rows["Large"] + 1, 2, 21.0)])

    def test_a_table_moved_off_its_place_is_left_alone(self):
        table, before = self.table(), dict(self.part)
        for down, right in ((1, 0), (0, 1)):
            FakeExcel.open_books = {self.path}
            FakeExcel.window = dt.View("unsaved", {(row + down, column + right): value
                                                   for (row, column), value in table.sheet.cells.items()})
            self.steps()
            self.assertEqual((self.part, FakeExcel.written, self.asked()), (before, [], []))

    def reopen(self, model):
        self.service = self.start()  # a new session: links.json is read again
        self.part.clear()
        self.part.update(model)
        self.application.log.clear()
        self.service.step()

    def test_an_edit_the_model_never_saved_is_not_taken_back_from_the_table(self):
        saved = dict(self.part)
        self.type(("Small", "Width@Sketch1", 12.5))
        self.steps()
        self.edit(("Small", "Width@Sketch1", 12.5))  # saved in Excel after SOLIDWORKS closed without saving
        FakeExcel.open_books, FakeExcel.window = set(), dt.View("saved")
        self.application.answers["SendMsgToUser2"] = dt.HIT_YES
        self.reopen(saved)
        self.assertEqual(len(self.asked()), 1)
        self.assertEqual((self.part["Small", "Width@Sketch1"], self.shown()["Small", "Width@Sketch1"]), (12.5, 12.5))

    def test_an_edit_the_model_saved_is_known_to_both(self):
        self.edit(("Small", "Width@Sketch1", 12.5))
        self.step()
        (self.folder / "plate.SLDPRT").write_bytes(b"saved")
        dt.os.utime(self.folder / "plate.SLDPRT", (1, 1))
        changed = self.part | {("Small", "Width@Sketch1"): 14.0}  # changed again elsewhere
        self.reopen(changed)
        self.assertEqual((self.asked(), self.shown()["Small", "Width@Sketch1"]), ([], 14.0))

    def test_what_the_model_wrote_into_the_window_is_not_an_edit_of_the_user(self):
        self.type(("Small", "Width@Sketch1", 12.5))
        self.steps()
        self.part["Large", "Width@Sketch1"] = 21.0
        self.step()
        self.assertEqual([change.value for change in FakeExcel.written], [21.0])
        self.type(("Large", "Width@Sketch1", 21))  # Excel has it now, still unsaved
        self.part["Large", "Width@Sketch1"] = 22.0  # and the model goes on at once
        self.steps()
        self.assertEqual(self.part["Large", "Width@Sketch1"], 22.0)
        self.step()
        self.assertEqual([change.value for change in FakeExcel.written], [21.0, 22.0])

    def test_changes_of_the_model_alone_reach_the_file_after_closing_unsaved(self):
        self.type()
        self.steps()
        self.part["Large", "Width@Sketch1"] = 21.0
        self.step()
        self.type(("Large", "Width@Sketch1", 21))
        self.steps()
        self.step()
        FakeExcel.open_books, FakeExcel.window = set(), dt.View("saved")
        self.steps()
        self.assertEqual((self.shown(), self.asked()), (self.part, []))

    def test_undo_in_solidworks_goes_back_into_the_window(self):
        self.type(("Small", "Width@Sketch1", 12.5))
        self.steps()
        self.part["Small", "Width@Sketch1"] = 10.0
        self.step()
        self.assertEqual([change.value for change in FakeExcel.written], [10.0])
        self.assertEqual(self.part["Small", "Width@Sketch1"], 10.0)

    def test_an_unsaved_edit_leaves_other_changes_of_the_model(self):
        self.settings["update_table"] = False
        self.part["Large", "Width@Sketch1"] = 21.0
        self.type(("Small", "Width@Sketch1", 12.5))
        self.steps()
        self.assertEqual((self.part["Small", "Width@Sketch1"], self.part["Large", "Width@Sketch1"]), (12.5, 21.0))

    def test_a_window_that_does_not_answer_changes_nothing(self):
        self.type(("Small", "Width@Sketch1", 12.5))
        self.steps()
        window, FakeExcel.window = FakeExcel.window, dt.View("unreadable")
        self.steps()
        self.assertEqual((self.part["Small", "Width@Sketch1"], self.asked(), FakeExcel.written), (12.5, [], []))
        FakeExcel.window = window
        self.type(("Small", "Width@Sketch1", 13))
        self.steps()
        self.assertEqual(self.part["Small", "Width@Sketch1"], 13.0)

    def test_without_permission_the_save_still_works_and_the_user_is_told_once(self):
        FakeExcel.open_books, FakeExcel.window = {self.path}, dt.View("denied")
        self.steps()
        self.steps()
        told = [entry for entry in self.application.answers["Frame"].log if entry[0] == "SetStatusBarText"]
        self.assertEqual([entry[1] for entry in told].count(WORDS.texts["locked"]), 1)
        self.edit(("Small", "Width@Sketch1", 12.5))
        self.step()
        self.assertEqual(self.part["Small", "Width@Sketch1"], 12.5)

    def test_live_edits_can_be_switched_off(self):
        self.settings["live"] = False
        self.type(("Small", "Width@Sketch1", 12.5))
        self.steps()
        self.assertEqual((self.part["Small", "Width@Sketch1"], FakeExcel.looks), (10.0, 0))

    def test_a_workbook_that_is_closed_costs_no_question_to_excel(self):
        self.steps()
        self.assertEqual(FakeExcel.looks, 0)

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
        self.assertEqual(self.asked(), [WORDS.texts["save_first"]])
        self.assertNotIn("RunCommand", [entry[0] for entry in self.application.log])  # it may never come back
        self.service.step()
        self.assertEqual(FakeExcel.opened, [])
        self.document.answers.update(GetPathName=MODEL, GetTitle="plate.SLDPRT")
        self.service.step()
        self.assertEqual(FakeExcel.opened, [self.path])

    def run_service(self, errors, session=None):
        """Runs the loop until `errors` are used up; returns how often a bridge was started and closed."""
        started, closed, errors = [], [], iter(errors)
        stopped = dt.Event()

        def bridge():
            started.append(FakeCalls())
            started[-1].application, started[-1].release = self.application, lambda: None
            started[-1].let_go = lambda: None
            started[-1].close = lambda: closed.append(1)

            def ready():
                error = next(errors, None)
                if error is None:
                    stopped.set()
                    return False
                raise error

            started[-1].ready = ready
            return started[-1]

        self.service.start_bridge, self.service.bridge = bridge, None
        self.service.rest = lambda stopped: stopped.is_set()
        with patch.object(dt, "AFTER_TIMEOUTS", 0):
            self.service.run(stopped)
        return len(started), len(closed)

    def test_solidworks_is_let_go_when_it_stops_answering(self):
        late = dt.ComError("timeout", "SOLIDWORKS did not answer within 30 s")
        self.assertEqual(self.run_service([late, late]), (2, 2))  # and tried again later
        self.assertEqual(self.run_service([late]), (1, 1))  # one late answer is no reason; closed at the end
        busy = dt.ComError("busy", "busy")
        self.assertEqual(self.run_service([late, busy, late, busy]), (1, 1))

    def test_the_first_error_is_the_one_reported(self):
        late, released = dt.ComError("timeout", "first"), []
        self.service.bridge.release = lambda: released.append(1)
        self.service.find_documents = lambda: (_ for _ in ()).throw(late)
        with self.assertRaises(dt.ComError) as caught:
            self.service.step()
        self.assertEqual((caught.exception, released), (late, []))
        self.service.find_documents = lambda: (_ for _ in ()).throw(ValueError("other"))
        with self.assertRaises(ValueError):
            self.service.step()
        self.assertEqual(released, [1])

    def test_solidworks_is_not_held_after_an_unsaved_model_was_closed(self):
        self.service.links.clear()
        self.document.answers.update(GetPathName="", GetTitle="Part1")
        self.request()
        self.service.step()
        self.assertEqual(self.held, [])  # waits for the save
        self.application.answers["ActiveDoc"] = None  # closed instead
        self.service.step()
        self.assertEqual(self.held, ["let go"])
        self.service.step()
        self.assertEqual((self.held, self.service.bridge), (["let go", "closed"], None))

    def test_solidworks_is_held_only_for_a_moment_while_no_table_is_open(self):
        opened = self.application.answers["GetOpenDocumentByName"]
        self.application.answers.update(GetOpenDocumentByName=None, ActiveDoc=None, GetDocumentCount=0)
        self.step()
        self.step()
        self.assertEqual(self.held, ["let go"])
        asked = len(self.application.log)
        self.service.step()  # not yet time to look again
        self.assertEqual((len(self.application.log), self.held), (asked, ["let go"]))
        self.service.documents_due = 0
        self.application.answers.update(GetOpenDocumentByName=opened, ActiveDoc=lambda: self.document, GetDocumentCount=1)
        self.part["Small", "Width@Sketch1"] = 11.0
        self.step()
        self.assertEqual(self.shown()["Small", "Width@Sketch1"], 11.0)
        self.assertEqual(self.held, ["let go"])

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


class WindowTests(unittest.TestCase):
    path = Path("/Users/me/Детали/plate - Design Table.xlsx")

    def parse(self, shown, formulas=(("", "D1@Sketch1"), ("Small", "12.5"))):
        return dt.Excel.parse_view(dt.json.dumps(["cells", shown, formulas, [[2, 2, 25.5], [2, 1, None]]]), self.path)

    def test_the_answer_of_excel(self):
        view = self.parse("Macintosh HD:Users:me:Детали:plate - Design Table.xlsx")
        self.assertEqual(view, dt.View("unsaved", {(1, 2): "D1@Sketch1", (2, 2): 25.5}, frozenset({(2, 1), (2, 2)})))
        self.assertEqual(dt.Excel.parse_view('["saved"]', self.path).state, "saved")
        for text in ("", "null", "[]", "[1]", '["x", 1, 2]', '["cells", 1, 2, 3]', '["error", -1712, "late"]'):
            self.assertEqual(dt.Excel.parse_view(text, self.path).state, "unreadable")

    def test_only_the_workbook_of_this_folder_counts(self):
        decomposed = dt.unicodedata.normalize("NFD", str(self.path))
        for shown in (str(self.path), decomposed, "https://d.docs.live.net/1/Детали/plate%20-%20Design%20Table.xlsx"):
            self.assertEqual(self.parse(shown).state, "unsaved", shown)
        self.assertEqual(self.parse("/Users/me/Other/plate - Design Table.xlsx").state, "unreadable")

    def test_reading_the_window_never_saves_or_sets_anything(self):
        inside = "".join(part.split("end tell")[0] for part in dt.Excel.READER.split("tell application")[1:])
        self.assertNotRegex(inside, r"\bsave\b|set (value|formula) of|activate|select|close")

    def test_the_reader_is_started_once_and_replaced_when_it_does_not_answer(self):
        started, popen = [], dt.sp.Popen
        reader = """import json, sys, time
for line in sys.stdin:
    book, sheet, area, seconds, in_front = json.loads(line)
    if book.startswith("late"):
        time.sleep(60)
    print(json.dumps(["error", -1743, ""] if book.startswith("no") else ["cells", "/a/" + book, [[sheet, area]], []]), flush=True)
"""

        def start(command, **options):
            started.append(command[0])
            return popen([sys.executable, "-c", reader], **options)

        self.addCleanup(dt.Excel.stop)
        with patch.object(dt.sp, "Popen", start):
            for _ in range(2):
                view = dt.Excel.view(Path("/a/б.xlsx"), "Лист", "A1:C9")
                self.assertEqual(view, dt.View("unsaved", {(1, 1): "Лист", (1, 2): "A1:C9"}))
            self.assertEqual(dt.Excel.view(Path("/a/no.xlsx"), "Лист", "A1:C9").state, "denied")
            self.assertEqual(len(started), 1)
            with self.assertRaises(OSError):
                dt.Excel.ask_reader(["late.xlsx", "Лист", "A1:C9", 0, False], 0.2)
            self.assertIsNone(dt.Excel.reader)
            self.assertEqual(dt.Excel.view(Path("/a/b.xlsx"), "Лист", "A1:C9").state, "unsaved")
            self.assertEqual(len(started), 2)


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
