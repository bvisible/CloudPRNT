"""What the desk and the POS call to print on a CloudPRNT printer and to open its cash drawer."""

import frappe
from frappe import _

from cloudprnt import drawer, guards
from cloudprnt import print_queue_manager as jobs
from cloudprnt.printers import all_printers, find_printer
from cloudprnt.receipt_markup import drawers_of_the_cash, get_receipt_markup, is_cash_sale

RECEIPT_DOCTYPES = ("Sales Invoice", "POS Invoice")

#: When the cash drawer opens with a receipt, per printer (CloudPRNT Printers.open_drawer).
DRAWER_FOR_CASH = "Cash payments"
DRAWER_ALWAYS = "Always"


@frappe.whitelist()
def print_receipt(doctype: str, name: str, printer: str | None = None):
	"""Print the till receipt of `doctype` `name` on `printer`, else on the printer of its till (POS Profile),
	else on the default printer. A receipt printed after its sale leaves the drawers of the till shut (see
	`_queue_receipt`). A `printer` the caller names must be the one set for the till the sale was made at (see
	`_may_print_on`)."""
	if doctype not in RECEIPT_DOCTYPES:
		frappe.throw(_("Receipts are printed for {0} only").format(", ".join(_(d) for d in RECEIPT_DOCTYPES)))
	# A receipt prints at the till: whoever makes sales there (a customer reading their own invoice does not).
	guards.require(doctype, "create")
	if not frappe.db.exists(doctype, name):
		frappe.throw(_("{0} {1} not found").format(_(doctype), name), frappe.DoesNotExistError)
	guards.require(doctype, "read", name)
	doc = frappe.get_doc(doctype, name)
	row = find_printer(printer) if printer else (_printer_for_profile(doc.get("pos_profile")) or find_printer())
	if printer and not _may_print_on(row, doc):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	return _queue_receipt(doc, row)


@frappe.whitelist()
def print_pos_invoice(invoice_name: str, printer: str | None = None, use_mqtt=False):
	"""Print the receipt of POS Invoice `invoice_name` (the POS Invoice form's button)."""
	guards.require("POS Invoice", "create")
	return print_receipt("POS Invoice", invoice_name, printer)


@frappe.whitelist()
def open_cash_drawer(printer: str | None = None, drawer_no: int = 1):
	"""Open the cash drawer wired to `printer` (the default printer when none), without printing: the first one, or the
	second (`drawer_no` 2), as the printer numbers them, whatever money each holds. The printer must be one the caller
	may open the drawer of (see `drawer.may_open`). Whoever sets the printers may try the second drawer before the
	printer row names what it holds."""
	guards.require("Sales Invoice", "create")
	row = find_printer(printer)
	if not drawer.may_open(row):
		# The settings of the till offer this button too: at a till, what is missing is the session.
		message = _("Open a till session first") if row.pos_profile else _("Not permitted")
		frappe.throw(message, frappe.PermissionError)
	sets_printers = frappe.has_permission("CloudPRNT Settings", "write")
	if drawer_no not in drawer.DRAWERS or (drawer_no == 2 and not row.second_drawer_mode and not sets_printers):
		frappe.throw(_("This till has no such cash drawer"))
	result = drawer.order_opening(row, (drawer_no,))
	# Every opening is journaled, this one from the desk too.
	drawer._record(
		row.pos_profile,
		"Other",
		_("Opened from the CloudPRNT settings"),
		"",
		row,
		result["job_token"],
		drawer_no=drawer_no,
	)
	return {"success": True, "message": _("Cash drawer opening sent to {0}").format(row.label), **result}


def print_on_submit(doc, method=None):
	"""doc_events on_submit: a POS sale prints its receipt on its till's printer where that printer is set to print
	receipts by itself, and opens the till's drawer as the printer is set to, with or without a receipt. A sale made
	offline and synced later does neither: its customer has left. Never stops the sale: a failure is logged."""
	if doc.doctype == "Sales Invoice" and not doc.get("is_pos"):
		return
	profile = doc.get("pos_profile")
	# Set by POS Next on a sale it syncs from a till that was offline.
	if not profile or doc.flags.get("pos_next_offline_sync"):
		return
	try:
		for row in all_printers():
			if row.pos_profile != profile:
				continue
			if row.auto_print:
				_queue_receipt(doc, row, at_the_sale=True)
			else:
				drawer.open_for_sale(doc, row, _drawers_of(doc, row))
	except Exception:
		frappe.log_error(f"CloudPRNT: the receipt of {doc.name} was not queued", frappe.get_traceback())


def _drawers_of(doc, row):
	"""The drawers of printer `row` that sale `doc` opens, (), (1,), (2,) or (1, 2): when, by CloudPRNT
	Printers.open_drawer; which, by the money that moved where the printer has a second drawer
	(CloudPRNT Printers.second_drawer_mode), and by the drawer that holds it (`drawer.wired`)."""
	rule = row.open_drawer or DRAWER_FOR_CASH
	if rule not in (DRAWER_ALWAYS, DRAWER_FOR_CASH):
		return ()
	if not row.get("second_drawer_mode"):
		return (1,) if rule == DRAWER_ALWAYS or is_cash_sale(doc) else ()
	drawers = drawers_of_the_cash(doc, row.second_drawer_mode)
	if rule == DRAWER_ALWAYS:
		drawers.add(1)
	# //// Neoffice — 1 and 2 are the money so far; which drawer of the printer holds it is a setting (2026-12-26)
	return tuple(sorted(drawer.wired(row)[holds - 1] for holds in drawers))


def _queue_receipt(doc, row, at_the_sale=False):
	"""Print the receipt of `doc` on `row`, with the drawers it opens. `at_the_sale`: the sale is being made, and opens
	its own. Later, the printer of its till opens none: it had its say at the sale, and opened them or left them shut (a
	sale made offline, whose customer had left; a second drawer that was not set yet). A printer that serves no till
	learns of a sale by its receipt alone (the desk's own point of sale): the first one opens them."""
	had_its_say = not at_the_sale and row.pos_profile and row.pos_profile == doc.get("pos_profile")
	drawers = () if had_its_say else drawer.still_shut(doc, _drawers_of(doc, row))
	paper = row.paper_width or frappe.db.get_single_value("CloudPRNT Settings", "default_paper_width")
	result = jobs.enqueue(
		row,
		get_receipt_markup(doc, paper_width=paper),
		reference_doctype=doc.doctype,
		reference_name=doc.name,
		open_drawer="end" if drawers else None,
		valid_seconds=jobs.RECEIPT_VALID_MINUTES * 60,
		drawers=drawers,
	)
	drawer.record_sale_opening(doc, row, result["job_token"], drawers)
	return {
		"success": True,
		"message": _("Receipt {0} sent to {1}").format(doc.name, row.label),
		"printer": row.label,
		**result,
	}


def _may_print_on(row, doc):
	"""Whether the receipt of `doc` may go to printer `row` when the caller names the printer: the printer set for the
	till (POS Profile) the sale was made at, and no other. A sale made at no till has no printer to name
	(maintenance#2381, as the kitchen tickets of #2079)."""
	profile = doc.get("pos_profile")
	if not profile:
		return False
	return row.get("pos_profile") == profile or row.get("name") == _profile_printer(profile)


def _profile_printer(profile):
	"""The name of the printer row that POS Profile `profile` itself names (the `cloudprnt_printer_name` custom field,
	which the desk's own point of sale reads), or None where the profile has no such field or has it unticked."""
	meta = frappe.get_meta("POS Profile")
	if not (meta.has_field("cloudprnt_printer") and meta.has_field("cloudprnt_printer_name")):
		return None
	values = frappe.db.get_value("POS Profile", profile, ["cloudprnt_printer", "cloudprnt_printer_name"], as_dict=True)
	return values.cloudprnt_printer_name if values and values.cloudprnt_printer else None


def _printer_for_profile(profile):
	if not profile:
		return None
	for row in all_printers():
		if row.pos_profile == profile:
			return row
	return None
