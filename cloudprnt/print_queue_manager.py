"""The print queue: the jobs waiting for a printer, and what became of each.

A job is Pending until its printer fetches it (Fetched), then Printed or Failed by the code the printer
confirms it with. It is kept as Star Document Markup and rendered when fetched, in the format the printer
asks for (render.py). A job is held by its printer row; jobs queued by MAC address alone (by callers written
before the rows had names to hold them) go to the printer that has that MAC.
"""

import json
import re
import uuid
from urllib.parse import unquote

import frappe
from frappe import _
from frappe.utils import add_to_date, get_datetime, now_datetime

from cloudprnt import render
from cloudprnt.printers import find_printer, normalize_mac, printer_for_mac

DOCTYPE = "CloudPRNT Print Queue"
MARKUP = "Markup"
COMMANDS = "Printer Commands"

#: A job fetched and never confirmed is marked failed after this long, rather than printed a second time.
UNCONFIRMED_AFTER_MINUTES = 10
#: A till receipt not printed within this long (printer off, shop offline) is not printed by surprise later:
#: the customer is gone, the cashier printed it again or did without. It expires, and can be printed again.
RECEIPT_VALID_MINUTES = 15
#: The cash drawer opens only this soon after it was asked to: a drawer never opens late, in front of nobody.
#: A receipt printed later still prints, without opening the drawer.
DRAWER_VALID_SECONDS = 60
#: Printed and failed jobs are kept this long, for support, then deleted.
KEEP_DAYS = 30

_HEX = re.compile(r"^[0-9A-Fa-f\s]+$")
_FIELDS = [
	"name",
	"job_token",
	"printer",
	"printer_mac",
	"status",
	"job_format",
	"job_data",
	"media_types",
	"media_type",
	"open_drawer",
	"drawers",
	"buzzer",
	"reference_doctype",
	"reference_name",
	"attempts",
	"expires_at",
	"drawer_sent",
	"creation",
]


def enqueue(
	printer,
	markup,
	reference_doctype=None,
	reference_name=None,
	open_drawer=None,
	buzzer=0,
	token=None,
	valid_seconds=None,
	kitchen_rows=None,
	drawers=(1,),
):
	"""Queue `markup` (Star Document Markup) for `printer` (row, row name, label or MAC; the default printer
	when empty). open_drawer: "start" or "end" opens the cash drawer at that end of the job; drawers: which ones, of
	the two a Star printer drives. valid_seconds: the job expires if no printer took it by then (None: it waits for as
	long as it takes). kitchen_rows: what a kitchen ticket prints, {dish: quantity}, remembered so that nothing is
	printed twice."""
	row = printer if isinstance(printer, dict) else find_printer(printer)
	opens = open_drawer in ("start", "end") and bool(drawers)
	return _insert(
		row,
		token=token or uuid.uuid4().hex,
		job_format=MARKUP,
		job_data=markup or "",
		open_drawer=open_drawer if opens else "",
		drawers=",".join(str(number) for number in sorted(set(drawers))) if opens else "",
		buzzer=int(buzzer or 0),
		reference_doctype=reference_doctype,
		reference_name=reference_name,
		expires_at=add_to_date(now_datetime(), seconds=valid_seconds) if valid_seconds else None,
		kitchen_rows=json.dumps(kitchen_rows, ensure_ascii=False) if kitchen_rows else None,
	)


def record_kitchen_rows(reference_name, kitchen_rows, reference_doctype="Sales Invoice"):
	"""Write down what the kitchen tickets of an order printed, with no ticket: {dish: quantity}, a negative quantity taking some back.

	//// Neoffice — the lines of a table's order that move to another order (a part of the ticket paid) take with them what the kitchen printed of them: the
	order they join has no ticket of its own, so its next save would print them again. The row is born Printed and holds nothing to print: no printer is ever
	given it, and the sum of `kitchen_rows` (`kitchen_ticket.printed_quantities`) is the only thing that reads it.
	"""
	if not kitchen_rows:
		return None
	job = frappe.get_doc(
		{
			"doctype": DOCTYPE,
			"job_token": uuid.uuid4().hex,
			"status": "Printed",
			"printed_at": now_datetime(),
			"reference_doctype": reference_doctype,
			"reference_name": reference_name,
			"invoice_name": reference_name if reference_doctype in ("POS Invoice", "Sales Invoice") else None,
			"kitchen_rows": json.dumps(kitchen_rows, ensure_ascii=False),
		}
	)
	# The order may be a draft the till rewrites, or one that is just gone: the row says what it says
	job.flags.ignore_links = True
	job.insert(ignore_permissions=True)
	return job.job_token


def add_job_to_queue(job_token, printer_mac, invoice_name=None, job_data=None, media_types=None):
	"""Queue a job the way callers written before enqueue() do (the payments app's terminal receipt).

	job_data is Star Document Markup, or printer commands as hex for the media types listed; with no job_data
	the receipt of POS Invoice `invoice_name` is printed.
	"""
	try:
		row = printer_for_mac(printer_mac) or find_printer(printer_mac)
		if job_data and len(job_data) > 100 and _HEX.match(job_data):
			return _insert(
				row,
				token=job_token,
				job_format=COMMANDS,
				job_data=re.sub(r"\s", "", job_data),
				media_types=json.dumps(media_types or ["application/vnd.star.starprnt"]),
			)
		if not job_data and invoice_name:
			from cloudprnt.receipt_markup import get_receipt_markup

			job_data = get_receipt_markup("POS Invoice", invoice_name)
		# A till receipt (the payments app's card slip, a POS Invoice): it expires like one.
		return enqueue(
			row,
			job_data,
			reference_doctype="POS Invoice" if invoice_name else None,
			reference_name=invoice_name,
			token=job_token,
			valid_seconds=RECEIPT_VALID_MINUTES * 60,
		)
	except Exception as error:
		frappe.log_error("CloudPRNT: a job could not be queued", frappe.get_traceback())
		return {"success": False, "message": str(error)}


def _insert(row, token, **values):
	job = frappe.get_doc(
		{
			"doctype": DOCTYPE,
			"job_token": token,
			"printer": row.name,
			"printer_mac": normalize_mac(row.mac_address) or "",
			"status": "Pending",
			"invoice_name": values.get("reference_name")
			if values.get("reference_doctype") in ("POS Invoice", "Sales Invoice")
			else None,
			**values,
		}
	)
	# A print job never fails on the document it names: the paper says what it says.
	job.flags.ignore_links = True
	job.insert(ignore_permissions=True)
	from cloudprnt import broker

	# A printer on the broker hears of the job as soon as it is committed, instead of at its next poll.
	broker.signal(row)
	return {"success": True, "job_token": token, "queue_position": queue_position(row, token)}


def _for_printer(row):
	"""SQL condition and values matching the jobs of printer `row`."""
	return (
		"(printer = %(printer)s or (ifnull(printer, '') = '' and printer_mac = %(mac)s))",
		{"printer": row.name, "mac": normalize_mac(row.mac_address) or "-"},
	)


def next_job(row):
	"""The oldest job waiting for printer `row`, or None. Its jobs past their time expire first."""
	condition, values = _for_printer(row)
	_expire(condition, values)
	jobs = frappe.db.sql(
		f"""select {', '.join(_FIELDS)} from `tab{DOCTYPE}`
		where status = 'Pending' and {condition} order by creation asc limit 1""",
		values,
		as_dict=True,
	)
	return jobs[0] if jobs else None


def get_job(row, token=None, statuses=("Pending", "Fetched")):
	"""Printer `row`'s job `token`; without a token (clients that send none), its oldest job in `statuses`."""
	condition, values = _for_printer(row)
	values.update(token=token or "", statuses=statuses)
	where = "job_token = %(token)s" if token else "status in %(statuses)s"
	jobs = frappe.db.sql(
		f"""select {', '.join(_FIELDS)} from `tab{DOCTYPE}`
		where {where} and {condition} order by creation asc limit 1""",
		values,
		as_dict=True,
	)
	return jobs[0] if jobs else None


def expire_jobs():
	"""Scheduled: jobs past their time expire even while their printer stays away."""
	_expire("1 = 1", {})


def _expire(condition, values):
	where = f"status = 'Pending' and expires_at is not null and expires_at < %(now)s and {condition}"
	values = {**values, "now": now_datetime()}
	tokens = frappe.db.sql_list(f"select job_token from `tab{DOCTYPE}` where {where}", values)
	if not tokens:
		return
	code = _("Not printed in time")
	frappe.db.sql(
		f"update `tab{DOCTYPE}` set status = 'Expired', result_code = %(code)s where {where} and job_token in %(tokens)s",
		{**values, "code": code, "tokens": tuple(tokens)},
	)
	from cloudprnt import drawer

	drawer.job_finished(tokens, drawer.NOT_OPENED, code)


def drawer_for(job):
	"""When the job opens the cash drawer ("start", "end" or None): never later than DRAWER_VALID_SECONDS after
	it was queued."""
	if not job.open_drawer:
		return None
	age = (now_datetime() - get_datetime(job.creation)).total_seconds()
	return job.open_drawer if age <= DRAWER_VALID_SECONDS else None


def drawers_of(job):
	"""The drawers job `job` opens, (1,), (2,) or both. A job queued before the second drawer existed says none: the
	first one."""
	return tuple(int(number) for number in (job.drawers or "1").split(","))


def queue_position(row, token):
	condition, values = _for_printer(row)
	tokens = frappe.db.sql_list(
		f"select job_token from `tab{DOCTYPE}` where status = 'Pending' and {condition} order by creation asc",
		values,
	)
	return tokens.index(token) + 1 if token in tokens else 0


def media_types_for(job, row):
	"""The formats job `job` can be fetched in by printer `row`."""
	if job.job_format == COMMANDS:
		try:
			return json.loads(job.media_types or "[]") or ["application/vnd.star.starprnt"]
		except ValueError:
			return ["application/vnd.star.starprnt"]
	return render.offered_media_types(printer_encodings(row))


def printer_encodings(row):
	try:
		return json.loads(row.media_types or "[]")
	except ValueError:
		return []


def render_job(job, media_type, row):
	"""The bytes of `job` in `media_type` for printer `row`. Raises render.RenderError."""
	if media_type not in media_types_for(job, row):
		raise render.RenderError(f"Job {job.job_token} is not offered as {media_type}")
	if job.job_format == COMMANDS:
		return bytes.fromhex(job.job_data or "")
	return render.render(
		job.job_data,
		media_type,
		paper_width=row.paper_width or frappe.db.get_single_value("CloudPRNT Settings", "default_paper_width"),
		print_dots=row.print_dots,
		drawer=drawer_for(job),
		buzzer=job.buzzer,
		drawers=drawers_of(job),
	)


def mark_fetched(job, media_type):
	frappe.db.set_value(
		DOCTYPE,
		job.name,
		{
			"status": "Fetched",
			"media_type": media_type,
			"fetched_at": now_datetime(),
			"attempts": (job.attempts or 0) + 1,
			# whether the bytes just rendered carried the drawer pulse (drawer_for, the same instant)
			"drawer_sent": 1 if drawer_for(job) else 0,
		},
		update_modified=False,
	)


def mark_confirmed(job, code):
	"""Record the code a printer confirmed `job` with: 2xx is printed, anything else failed."""
	code = unquote(str(code or "")).strip()
	printed = not code or code[:1] == "2"
	frappe.db.set_value(
		DOCTYPE,
		job.name,
		{
			"status": "Printed" if printed else "Failed",
			"result_code": code[:140],
			"printed_at": now_datetime() if printed else None,
		},
		update_modified=False,
	)
	if job.open_drawer:
		from cloudprnt import drawer

		if printed and job.drawer_sent:
			drawer.job_finished([job.job_token], drawer.OPENED, code, render.drawers_ordered(drawers_of(job), job.media_type))
			# What is left waiting is a drawer the job could not name in the format the printer took it in.
			drawer.job_finished(
				[job.job_token], drawer.NOT_OPENED, _("This printer takes plain text only: it cannot open a second drawer")
			)
		elif printed:
			drawer.job_finished([job.job_token], drawer.NOT_OPENED, _("Printed too late: the drawer stayed shut"))
		else:
			drawer.job_finished([job.job_token], drawer.NOT_OPENED, code)
	return printed


def fail_unconfirmed_jobs():
	"""Scheduled: a job fetched long ago and never confirmed did not print as far as anyone knows."""
	before = add_to_date(now_datetime(), minutes=-UNCONFIRMED_AFTER_MINUTES)
	tokens = frappe.db.sql_list(
		f"select job_token from `tab{DOCTYPE}` where status = 'Fetched' and fetched_at < %(before)s",
		{"before": before},
	)
	if not tokens:
		return
	code = _("No confirmation from the printer")
	frappe.db.sql(
		f"""update `tab{DOCTYPE}` set status = 'Failed', result_code = %(code)s
		where status = 'Fetched' and job_token in %(tokens)s""",
		{"code": code, "tokens": tuple(tokens)},
	)
	from cloudprnt import drawer

	drawer.job_finished(tokens, drawer.NOT_OPENED, code)


def delete_old_jobs():
	"""Scheduled: printed, failed and expired jobs go after KEEP_DAYS."""
	frappe.db.delete(
		DOCTYPE,
		{
			"status": ("in", ("Printed", "Failed", "Expired")),
			"creation": ("<", add_to_date(now_datetime(), days=-KEEP_DAYS)),
		},
	)


@frappe.whitelist()
def print_again(job):
	"""Queue a printed, failed or expired job once more, as a new job (from the queue's form)."""
	from cloudprnt import guards

	guards.require("CloudPRNT Settings", "write")
	guards.require(DOCTYPE, "read")
	source = frappe.get_doc(DOCTYPE, job)
	row = frappe._dict(name=source.printer, mac_address=source.printer_mac)
	if source.printer:
		from cloudprnt.printers import get_printer

		row = get_printer(source.printer) or row
	values = {
		field: source.get(field)
		for field in ("job_format", "job_data", "media_types", "buzzer", "reference_doctype", "reference_name")
	}
	# A copy of a receipt does not open the cash drawer a second time.
	result = _insert(
		row,
		token=uuid.uuid4().hex,
		open_drawer="",
		expires_at=add_to_date(now_datetime(), minutes=RECEIPT_VALID_MINUTES),
		**values,
	)
	frappe.msgprint(_("The job was queued again"), alert=True)
	return result
