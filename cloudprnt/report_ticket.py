"""A report printed on the receipt printer of a till: a title, sections of rows, a foot.

The app that knows what its report says (POS Next: the end-of-day report) hands over the words and the figures already
translated and formatted; this module lays them out for the paper (Star Document Markup, the columns laid out by cputil
for the paper width of the printer, so the same report fits a 58 mm and an 80 mm roll) and queues the job on the receipt
printer of the till. It is not a receipt: it never opens the cash drawer.

Nothing here is whitelisted: the caller checks who may print which document before it calls `print_report`.

A report is a dict:

	{
		"title": "END-OF-DAY REPORT",
		"lines": ["Company", "Address"],            # centred under the title
		"sections": [
			{
				"title": "Sales Totals",
				"rows": [
					{"label": "Net", "value": "100.00"},                 # a label and a figure, on one line
					{"label": "Grand Total", "value": "108.10", "bold": True},
					{"text": "Tiramisu", "bold": True},                   # a line of text, as it is
				],
			},
		],
		"footer": ["Printed at 13.12.2026 16:20"],                    # centred, under a rule
	}
"""

import frappe
from frappe import _

from cloudprnt import print_queue_manager as jobs
from cloudprnt.api import _printer_for_profile
from cloudprnt.receipt_markup import LINE_CHARS, _column, _text, _width

#: A report may wait for a printer that is out of paper, but is not printed by surprise the next day: it expires after
#: this long and can be printed again.
REPORT_VALID_MINUTES = 60


class NoReportPrinter(frappe.ValidationError):
	"""The till has no CloudPRNT receipt printer: the caller prints the report another way."""


def get_report_markup(report, paper_width=80):
	"""`report` (see the module's docstring) as Star Document Markup for a roll `paper_width` mm wide."""
	rule = "-" * LINE_CHARS.get(_width(paper_width), 48)
	lines = ["[align: centre]", f"[bold: on]{_text(report.get('title'))}[bold: off]"]
	lines += [_text(line) for line in report.get("lines") or []]
	lines.append("[align: left]")

	for section in report.get("sections") or []:
		lines += ["", rule, f"[bold: on]{_text(section.get('title'))}[bold: off]"]
		for row in section.get("rows") or []:
			line = _column(row.get("label"), row.get("value")) if "label" in row else _text(row.get("text"))
			lines.append(f"[bold: on]{line}[bold: off]" if row.get("bold") else line)

	footer = report.get("footer") or []
	if footer:
		lines += ["", rule, "[align: centre]"] + [_text(line) for line in footer] + ["[align: left]"]
	lines += ["", "[feed: length 3mm]", "[cut: feed; partial]"]
	return "\n".join(lines)


def print_report(report, pos_profile, reference_doctype=None, reference_name=None):
	"""Queue `report` on the receipt printer of the till `pos_profile`, and say which printer takes it.

	Raises NoReportPrinter where no CloudPRNT printer prints the receipts of that till."""
	row = _printer_for_profile(pos_profile)
	if not row:
		frappe.throw(
			_("No CloudPRNT printer prints the receipts of the till {0}").format(pos_profile), NoReportPrinter
		)
	paper = row.paper_width or frappe.db.get_single_value("CloudPRNT Settings", "default_paper_width")
	result = jobs.enqueue(
		row,
		get_report_markup(report, paper_width=paper),
		reference_doctype=reference_doctype,
		reference_name=reference_name,
		valid_seconds=REPORT_VALID_MINUTES * 60,
	)
	return {"success": True, "printer": row.label, **result}
