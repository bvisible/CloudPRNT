"""The cash drawer, opened from the till, and the journal of its openings (Cash Drawer Opening).

Every opening is written down: with a cash sale (reason Sale, the sale linked), or alone, by a cashier whose
till session is open, with a reason (and a note for Other). The printer's answer completes the line: Opened
when it printed the job with the drawer pulse, Not opened when the job failed, expired, or came too late for the
drawer. The journal is kept; the print queue behind it is not.

A Star printer drives two drawers through its one socket, each on its own wire. The second is an option of the printer
row (`second_drawer_mode`: the mode of payment whose cash it holds, such as the euros of a till that takes them); each
drawer opened has its own line in the journal. Which of the two holds that money is a setting (`second_drawer_no`, asked
on 2026-12-26): see `wired`.
"""

import frappe
from frappe import _
from frappe.utils import cint, now_datetime  # //// Neoffice — the swap of the two drawers (asked on 2026-12-26)

from cloudprnt import guards
from cloudprnt import print_queue_manager as jobs
from cloudprnt.printers import all_printers

DOCTYPE = "Cash Drawer Opening"
SALE = "Sale"
#: The reasons a cashier picks from to open the drawer without a sale.
REASONS = ("Give change", "Cash float", "Change error", "Other")
OPENED = "Opened"
NOT_OPENED = "Not opened"
SENT = "Sent"
#: The drawers of a printer, by their number: what the journal calls them (Cash Drawer Opening.drawer).
DRAWERS = {1: "Drawer 1", 2: "Drawer 2"}


# //// Neoffice — added function (no upstream equivalent): the two drawers are swapped by a setting, not by their cables
# //// (asked on 2026-12-26)
def wired(row):
	"""Where the money of printer `row` is: the number of the drawer that holds the till's own cash, then the number of the
	one that holds the cash of `second_drawer_mode`. (1, 2), or (2, 1) when the setting swaps them. A printer with one
	drawer has the first, whatever the swap says."""
	return (2, 1) if row.get("second_drawer_mode") and cint(row.get("second_drawer_no")) == 1 else (1, 2)


@frappe.whitelist()
def open_from_till(
	pos_profile: str | None,
	reason: str | None,
	note: str | None = None,
	pos_opening_shift: str | None = None,
	drawer_no: int = 1,
):
	"""Open the cash drawer of till `pos_profile` without a sale, for `reason` (one of REASONS; Other needs a
	note): the one of its own cash, or the second (`drawer_no` 2: the one that holds the cash of `second_drawer_mode`)
	where the till has one; `wired` says which drawer of the printer that is. Any cashier whose till session on that
	profile is open may; the opening is journaled to them."""
	guards.require("Sales Invoice", "create")
	if reason not in REASONS:
		frappe.throw(_("Choose why the drawer is opened"))
	note = (note or "").strip()
	if reason == "Other" and not note:
		frappe.throw(_("Say why the drawer is opened"))
	pos_opening_shift = _open_session(pos_profile, pos_opening_shift)
	row = till_printer(pos_profile)
	if not row:
		frappe.throw(_("No CloudPRNT printer is set for this till"))
	if drawer_no not in DRAWERS or (drawer_no == 2 and not row.second_drawer_mode):
		frappe.throw(_("This till has no such cash drawer"))
	# //// Neoffice — the till names a drawer by the money it holds, the printer by its number (2026-12-26)
	number = wired(row)[drawer_no - 1]
	result = order_opening(row, (number,))
	opening = _record(pos_profile, reason, note, pos_opening_shift, row, result["job_token"], drawer_no=number)
	return {"opening": opening, "printer": row.label}


def order_opening(row, drawers=(1,)):
	"""Queue the opening of `drawers` alone, nothing printed, on printer `row`."""
	return jobs.enqueue(
		row,
		"",
		open_drawer="start",
		token=f"drawer-{frappe.generate_hash(length=12)}",
		valid_seconds=jobs.DRAWER_VALID_SECONDS,
		drawers=drawers,
	)


@frappe.whitelist()
def opening_status(opening: str):
	"""Where the opening `opening` stands: Sent (waiting for the printer), Opened or Not opened."""
	guards.require("Sales Invoice", "create")
	row = frappe.db.get_value(DOCTYPE, opening, ["user", "result", "result_detail", "printer"], as_dict=True)
	if not row:
		frappe.throw(_("{0} {1} not found").format(_(DOCTYPE), opening), frappe.DoesNotExistError)
	if row.user != frappe.session.user:
		guards.require(DOCTYPE, "read")
	return {"result": row.result, "label": _(row.result), "detail": row.result_detail, "printer": row.printer}


@frappe.whitelist()
def shift_summary(pos_opening_shift: str):
	"""The drawer openings of till session `pos_opening_shift`, for its closing: all, without a sale, not opened.

	The session is a name, typed as text: Frappe refuses a list or a dict before the method runs, so the owner
	check and the count read the same session (audit of 06.11)."""
	guards.require("Sales Invoice", "create")
	if frappe.db.exists("DocType", "POS Opening Shift"):
		owner = frappe.db.get_value("POS Opening Shift", pos_opening_shift, "user")
		if owner != frappe.session.user:
			guards.require(DOCTYPE, "read")
	rows = frappe.get_all(DOCTYPE, filters={"pos_opening_shift": pos_opening_shift}, fields=["reason", "result"])
	return {
		"total": len(rows),
		"without_sale": sum(1 for row in rows if row.reason != SALE),
		"not_opened": sum(1 for row in rows if row.result == NOT_OPENED),
	}


def still_shut(doc, drawers):
	"""`drawers`, or none once sale `doc` opened any: a sale opens its drawers once, all together. One it did not open then
	(the second drawer was not set yet) is not opened by a receipt printed days later."""
	opened = frappe.db.exists(
		DOCTYPE, {"reference_doctype": doc.doctype, "reference_name": doc.name, "reason": SALE}
	)
	return () if opened else tuple(drawers)


def open_for_sale(doc, row, drawers=(1,)):
	"""Open `drawers` for sale `doc` on its till's printer `row`, without a receipt (the till prints none by
	itself). A sale opens them once."""
	drawers = still_shut(doc, drawers)
	if not drawers:
		return None
	result = order_opening(row, drawers)
	record_sale_opening(doc, row, result["job_token"], drawers)
	return result


def record_sale_opening(doc, row, job_token, drawers=(1,)):
	"""Journal the drawers a cash sale opens, a line for each."""
	for number in drawers:
		_record(
			doc.get("pos_profile"),
			SALE,
			"",
			doc.get("posa_pos_opening_shift") or "",
			row,
			job_token,
			reference=(doc.doctype, doc.name),
			drawer_no=number,
		)


def job_finished(tokens, result, detail="", drawers=tuple(DRAWERS)):
	"""The print queue's answer for the jobs `tokens`: their openings still waiting take `result`, those of `drawers`
	(both when none are named)."""
	tokens = [token for token in tokens or [] if token]
	if not tokens or not drawers:
		return
	frappe.db.sql(
		f"""update `tab{DOCTYPE}` set result = %(result)s, result_detail = %(detail)s
		where print_job in %(tokens)s and result = %(sent)s and drawer in %(drawers)s""",
		{
			"result": result,
			"detail": (detail or "")[:140],
			"tokens": tuple(tokens),
			"sent": SENT,
			"drawers": tuple(DRAWERS[number] for number in drawers),
		},
	)


def till_printer(pos_profile):
	"""The printer row that prints the receipts of till `pos_profile`, or None."""
	for row in all_printers():
		if pos_profile and row.pos_profile == pos_profile:
			return row
	return None


def may_open(row):
	"""Whether the caller may open, without a sale, the drawer wired to printer `row` (maintenance#2381): a cashier
	at the till the printer is set for, with an open till session there where POS Next keeps them (as
	`open_from_till`), or a System Manager (the settings form's button, which tests a drawer on any printer).
	"Desk User" holds write on the printer settings, so that permission says nothing of which till is the caller's."""
	if "System Manager" in frappe.get_roles():
		return True
	profile = row.get("pos_profile")
	if not profile:
		return False
	return not frappe.db.exists("DocType", "POS Opening Shift") or bool(_open_shift(profile))


def _open_shift(pos_profile, pos_opening_shift=None):
	"""The name of the caller's open till session on `pos_profile` (POS Next's POS Opening Shift), or None."""
	filters = {"user": frappe.session.user, "pos_profile": pos_profile, "status": "Open", "docstatus": 1}
	if pos_opening_shift:
		filters["name"] = pos_opening_shift
	return frappe.db.get_value("POS Opening Shift", filters, "name")


def _open_session(pos_profile, pos_opening_shift):
	"""The caller's open till session on `pos_profile` (POS Next's POS Opening Shift). Without POS Next, the
	permission to sell is the only gate."""
	if not frappe.db.exists("DocType", "POS Opening Shift"):
		return pos_opening_shift or ""
	shift = _open_shift(pos_profile, pos_opening_shift)
	if not shift:
		frappe.throw(_("Open a till session first"), frappe.PermissionError)
	return shift


def _record(pos_profile, reason, note, pos_opening_shift, row, job_token, reference=(None, None), drawer_no=1):
	opening = frappe.get_doc(
		{
			"doctype": DOCTYPE,
			"opened_at": now_datetime(),
			"pos_profile": pos_profile or None,
			"user": frappe.session.user,
			"pos_opening_shift": pos_opening_shift or "",
			"reason": reason,
			"note": note or "",
			"reference_doctype": reference[0],
			"reference_name": reference[1],
			"printer": row.label,
			"drawer": DRAWERS[drawer_no],
			"print_job": job_token,
			"result": SENT,
		}
	)
	# A journal line is written whatever became of what it names (a till renamed, a sale deleted since).
	opening.flags.ignore_links = True
	opening.insert(ignore_permissions=True)
	return opening.name
