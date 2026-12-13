"""The report ticket: any app's report laid out for a till's receipt printer, never opening the cash drawer.

Layout tests, from a report written by hand (no site data), and the queueing of the job on the printer of the till,
with the queue and the printer lookup replaced by recorders.
"""

import re
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from cloudprnt import report_ticket
from cloudprnt.report_ticket import NoReportPrinter, get_report_markup, print_report
from cloudprnt.tests.hostile_text import CLEAN, HOSTILE, unsafe_characters

REPORT = {
	"title": "END-OF-DAY REPORT",
	"lines": ["Chez Marie", "1 rue du Lac, 1200 Genève"],
	"sections": [
		{
			"title": "Sales Totals",
			"rows": [
				{"label": "Net", "value": "100.00"},
				{"label": "Grand Total", "value": "108.10", "bold": True},
			],
		},
		{"title": "Items Sold", "rows": [{"text": "Tiramisu", "bold": True}, {"label": "Qty: 2.00", "value": "16.00"}]},
	],
	"footer": ["Printed at 13.12.2026 16:20"],
}


class TestReportMarkup(FrappeTestCase):
	def test_the_report_reads_top_to_bottom_and_ends_on_a_cut(self):
		markup = get_report_markup(REPORT)
		lines = markup.split("\n")

		self.assertEqual(lines[0], "[align: centre]")
		self.assertEqual(lines[1], "[bold: on]END-OF-DAY REPORT[bold: off]")
		self.assertIn("Chez Marie", lines)
		self.assertLess(markup.index("Sales Totals"), markup.index("Items Sold"))
		self.assertIn("[column: left Net; right 100.00]", markup)
		self.assertIn("[bold: on][column: left Grand Total; right 108.10][bold: off]", markup)
		self.assertIn("[bold: on]Tiramisu[bold: off]", markup)
		self.assertEqual(lines[-1], "[cut: feed; partial]")

	def test_a_rule_fills_the_paper_it_is_printed_on(self):
		self.assertIn("-" * 48, get_report_markup(REPORT, paper_width=80).split("\n"))
		self.assertIn("-" * 32, get_report_markup(REPORT, paper_width=58).split("\n"))

	def test_a_report_without_a_footer_or_sections_still_prints_its_title(self):
		markup = get_report_markup({"title": "Empty"})

		self.assertIn("Empty", markup)
		self.assertNotIn("-" * 10, markup)

	def test_it_never_opens_the_cash_drawer(self):
		self.assertNotIn("drawer", get_report_markup(REPORT).lower())

	def test_a_text_typed_by_a_person_never_drives_the_printer(self):
		report = {
			"title": HOSTILE,
			"lines": [HOSTILE],
			"sections": [
				{"title": HOSTILE, "rows": [{"label": HOSTILE, "value": HOSTILE}, {"text": HOSTILE}]},
			],
			"footer": [HOSTILE],
		}
		markup = get_report_markup(report)

		self.assertEqual(unsafe_characters(markup), [])
		self.assertIn(CLEAN, markup)

	def test_a_bracket_in_a_text_is_not_a_tag(self):
		markup = get_report_markup({"title": "T", "sections": [{"title": "S", "rows": [{"text": "[cut: feed]"}]}]})

		self.assertIn("\\[cut: feed\\]", markup)
		# Only the report's own cut is a tag: the one in the text is escaped, so it does not count
		self.assertEqual(len(re.findall(r"(?<!\\)\[cut:", markup)), 1)


class TestPrintReport(FrappeTestCase):
	def _row(self, **values):
		return frappe._dict(label="Star Bar", paper_width=80, **values)

	def test_it_is_queued_on_the_printer_of_the_till_and_expires(self):
		queued = {}

		def enqueue(printer, markup, **values):
			queued.update(printer=printer, markup=markup, **values)
			return {"job_token": "abc"}

		with (
			patch.object(report_ticket, "_printer_for_profile", return_value=self._row()) as lookup,
			patch.object(report_ticket.jobs, "enqueue", side_effect=enqueue),
		):
			result = print_report(REPORT, "Bar till", "POS Closing Shift", "POSA-CS-26-0000001")

		lookup.assert_called_once_with("Bar till")
		self.assertEqual(result, {"success": True, "printer": "Star Bar", "job_token": "abc"})
		self.assertEqual(queued["printer"].label, "Star Bar")
		self.assertIn("END-OF-DAY REPORT", queued["markup"])
		self.assertEqual((queued["reference_doctype"], queued["reference_name"]), ("POS Closing Shift", "POSA-CS-26-0000001"))
		self.assertEqual(queued["valid_seconds"], report_ticket.REPORT_VALID_MINUTES * 60)
		self.assertNotIn("open_drawer", queued)

	def test_a_till_with_no_printer_says_so(self):
		with (
			patch.object(report_ticket, "_printer_for_profile", return_value=None),
			patch.object(report_ticket.jobs, "enqueue") as enqueue,
		):
			with self.assertRaises(NoReportPrinter):
				print_report(REPORT, "Counter till")

		enqueue.assert_not_called()

	def test_a_printer_with_no_paper_width_takes_the_default_of_the_settings(self):
		row = frappe._dict(label="Star Bar", paper_width=None)
		with (
			patch.object(report_ticket, "_printer_for_profile", return_value=row),
			patch.object(report_ticket.frappe.db, "get_single_value", return_value=58) as default,
			patch.object(report_ticket.jobs, "enqueue", return_value={"job_token": "x"}) as enqueue,
		):
			print_report(REPORT, "Bar till")

		default.assert_called_once_with("CloudPRNT Settings", "default_paper_width")
		self.assertIn("-" * 32, enqueue.call_args.args[1].split("\n"))
