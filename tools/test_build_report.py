import json
import unittest

import build_report as report


class BuildReportTests(unittest.TestCase):
    def test_personal_data_leaves_the_log(self):
        text = ("/Users/anna/port/main.swift:3: error: x\n/Volumes/Anna Disk/a\nmail anna@example.com on Annas-Mac\n"
                "token=abc123 ghp_abcDEF https://u:pw@github.com/x 192.168.1.4\nserial: C02XK\n9710 0123 4567 8901 2345 6789\nanna")
        clean = report.redact(text, ["anna", "Annas-Mac"])
        for private in ("anna", "example.com", "Annas", "abc123", "ghp_", "pw@", "192.168", "C02XK", "9710"):
            self.assertNotIn(private.lower(), clean.lower())
        self.assertIn("main.swift:3: error: x", clean)
        # Paths and versions a fix needs are kept.
        self.assertEqual(report.redact("rustc 1.92.0 sources/annals.rs", ["anna"]), "rustc 1.92.0 sources/annals.rs")

    def test_only_a_sentry_address_is_used(self):
        self.assertEqual(report.address("https://abc@o1.ingest.de.sentry.io/42"),
                         ("https://o1.ingest.de.sentry.io/api/42/envelope/", "abc"))
        for wrong in ("", "http://abc@host/42", "https://host/42", "https://abc@host/x"):
            self.assertIsNone(report.address(wrong))

    def test_the_envelope_reads_back_by_its_lengths(self):
        body = report.envelope("Build the app", "a\nerror: ünknown type\n", "0.11.0", "abc1234", "2026-12-26T00:00:00+00:00")
        first, rest = body.split(b"\n", 1)
        items = []
        while rest:
            header, rest = rest.split(b"\n", 1)
            header = json.loads(header)
            items.append((header, rest[:header["length"]]))
            self.assertEqual(rest[header["length"]:header["length"] + 1], b"\n")
            rest = rest[header["length"] + 1:]
        event = json.loads(items[0][1])
        self.assertEqual([header["type"] for header, _ in items], ["event", "attachment"])
        self.assertEqual(json.loads(first)["event_id"], event["event_id"])
        self.assertEqual(event["message"]["formatted"], "build.sh: Build the app: error: ünknown type")
        self.assertNotIn("user", event)
        self.assertEqual(event["sdk"]["settings"], {"infer_ip": "never"})


if __name__ == "__main__":
    unittest.main()
