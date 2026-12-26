"""A second cash drawer on the same Star printer (asked on 2026-12-22: a till that also takes euros).

A Star printer drives two drawers through one socket: drawer 1 by BEL, drawer 2 by SUB. The second one is an option of
the printer row, named by the mode of payment whose cash it holds; a till that names none works as it always did.
"""

import re
import unittest
from unittest.mock import patch

import frappe
from frappe.tests.roles import as_role, make_persona
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, now_datetime

from cloudprnt import api, drawer, render, till
from cloudprnt import print_queue_manager as jobs
from cloudprnt.cloudprnt.doctype.cloudprnt_settings.cloudprnt_settings import pair_printer
from cloudprnt.printers import get_printer, update_printer
from cloudprnt.tests.test_drawer import _remove_rows, print_later
from cloudprnt.tests.test_protocol import MAC, printer_request

PROFILE = "_Test CloudPRNT Two Drawers"
FRANCS = "_Test CloudPRNT Francs"
EUROS = "_Test CloudPRNT Euros"
CARD = "_Test CloudPRNT Card"
COMPANY = "_Test CloudPRNT Company"
#: The company's account the euros go through, as the mode of payment names it; and the francs of the till.
EUROS_ACCOUNT = "_Test CloudPRNT Euros account"
FRANCS_ACCOUNT = "_Test CloudPRNT Francs account"
SHIFT = "_Test CloudPRNT shift of the two drawers"
STARPRNT = "application/vnd.star.starprnt"
HAS_POS_NEXT = bool(frappe.db.exists("DocType", "POS Opening Shift"))
#: Who sells at the till: its cashier. Without POS Next there is none, and ERPNext's own rights let the accountant, not the
#: seller, make a sale: the app's own site of tests is such a site.
SELLER = "cashier" if frappe.db.exists("Role", "POSNext Cashier") else "accountant"

needs_cputil = unittest.skipUnless(render.cputil_available(), "cputil runs on linux x86-64 only")


def sale(name, *payments, change=0, change_account=FRANCS_ACCOUNT):
	"""A POS sale of the test till, as the on_submit hook reads it: `payments` are (mode of payment, amount)."""
	return frappe._dict(
		doctype="Sales Invoice",
		name=name,
		company=COMPANY,
		is_pos=1,
		pos_profile=PROFILE,
		posa_pos_opening_shift=SHIFT,
		payments=[frappe._dict(mode_of_payment=mode, amount=amount) for mode, amount in payments],
		change_amount=change,
		account_for_change_amount=change_account,
		flags=frappe._dict(),
	)


class SecondDrawerCase(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		# The scenery: three modes of payment, the account the euros go through, a printer set for the till.
		for mode, kind in ((FRANCS, "Cash"), (EUROS, "Cash"), (CARD, "Bank")):
			if not frappe.db.exists("Mode of Payment", mode):
				frappe.get_doc({"doctype": "Mode of Payment", "mode_of_payment": mode, "type": kind, "enabled": 1}).insert()
		frappe.db.delete("Mode of Payment Account", {"parent": EUROS})
		account = frappe.new_doc("Mode of Payment Account")
		account.update(
			{
				"parent": EUROS,
				"parenttype": "Mode of Payment",
				"parentfield": "accounts",
				"company": COMPANY,
				"default_account": EUROS_ACCOUNT,
				"idx": 1,
			}
		)
		account.db_insert()
		cls.printer = pair_printer(label="_Test CloudPRNT two drawers")["printer"]
		cls.user = get_printer(cls.printer).device_user
		update_printer(cls.printer, {"mac_address": MAC, "last_seen": "2026-01-01 00:00:00", "pos_profile": PROFILE})
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		_remove_rows([cls.printer])
		frappe.db.delete(drawer.DOCTYPE, {"pos_profile": PROFILE})
		frappe.db.delete("Mode of Payment Account", {"parent": EUROS})
		for mode in (FRANCS, EUROS, CARD):
			frappe.delete_doc("Mode of Payment", mode, force=True, ignore_permissions=True)
		frappe.db.commit()
		super().tearDownClass()

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.delete(jobs.DOCTYPE, {"printer": self.printer})
		frappe.db.delete(drawer.DOCTYPE, {"pos_profile": PROFILE})
		frappe.cache().delete_keys("cloudprnt_")
		# //// Neoffice — the swap of the two drawers (asked on 2026-12-26)
		update_printer(
			self.printer,
			{"auto_print": 0, "open_drawer": "Cash payments", "second_drawer_mode": EUROS, "second_drawer_no": "2"},
		)

	def lines(self, name):
		"""The drawers sale `name` opened, by the journal."""
		return sorted(frappe.get_all(drawer.DOCTYPE, filters={"reference_name": name}, pluck="drawer"))

	def drawers_opened_by_the_receipt_of(self, paid):
		"""What the job of its receipt, printed later, asks the printer to open: "" for none."""
		token = print_later(paid)["job_token"]
		return frappe.db.get_value(jobs.DOCTYPE, {"job_token": token}, "drawers") or ""

	def fetch(self, token, media_type=STARPRNT):
		return printer_request("GET", self.user, query={"mac": MAC, "type": media_type, "token": token})

	def confirm(self, token, code="200 OK"):
		printer_request("DELETE", self.user, query={"mac": MAC, "token": token, "code": code})


class TestWhichDrawerASaleOpens(SecondDrawerCase):
	def opened_by(self, *payments, **values):
		return api._drawers_of(sale("ACC-SINV-TEST-0200", *payments, **values), get_printer(self.printer))

	def test_the_drawer_of_each_money_that_moved_opens(self):
		for what, drawers, payments, values in (
			("francs", (1,), [(FRANCS, 20)], {}),
			("francs, with change", (1,), [(FRANCS, 50)], {"change": 30}),
			("the exact euros", (2,), [(EUROS, 20)], {}),
			("euros, change in francs", (1, 2), [(EUROS, 46.5)], {"change": 6.5}),
			("euros, change in euros", (2,), [(EUROS, 46.5)], {"change": 6.5, "change_account": EUROS_ACCOUNT}),
			("part euros, part francs", (1, 2), [(EUROS, 18.6), (FRANCS, 10)], {}),
			("part euros, part card", (2,), [(EUROS, 18.6), (CARD, 10)], {}),
			("a card", (), [(CARD, 10)], {}),
			("a card, the euros left at zero", (), [(CARD, 10), (EUROS, 0)], {}),
			("euros given back on a return", (2,), [(EUROS, -20)], {}),
		):
			with self.subTest(what):
				self.assertEqual(self.opened_by(*payments, **values), drawers)

	def test_a_printer_with_no_second_drawer_opens_the_first_as_it_always_did(self):
		update_printer(self.printer, {"second_drawer_mode": None})
		self.assertEqual(self.opened_by((EUROS, 20)), (1,))
		self.assertEqual(self.opened_by((FRANCS, 20)), (1,))
		self.assertEqual(self.opened_by((CARD, 20)), ())

	# //// Neoffice — the swap of the two drawers, here and in the two classes below (asked on 2026-12-26)
	def test_the_two_drawers_are_swapped_by_a_setting(self):
		"""Which of the printer's two outputs opens the drawer of the euros is a setting, whatever the cables do (asked on 2026-12-26)."""
		update_printer(self.printer, {"second_drawer_no": "1"})
		for what, drawers, payments, values in (
			("francs", (2,), [(FRANCS, 50)], {"change": 30}),
			("the exact euros", (1,), [(EUROS, 20)], {}),
			("euros, change in francs", (1, 2), [(EUROS, 46.5)], {"change": 6.5}),
			("euros, change in euros", (1,), [(EUROS, 46.5)], {"change": 6.5, "change_account": EUROS_ACCOUNT}),
			("a card", (), [(CARD, 10)], {}),
		):
			with self.subTest(what):
				self.assertEqual(self.opened_by(*payments, **values), drawers)
		update_printer(self.printer, {"open_drawer": "Always"})
		self.assertEqual(self.opened_by((CARD, 20)), (2,), "the till's own drawer, where it is now")

	def test_one_drawer_is_the_first_whatever_the_swap_says(self):
		update_printer(self.printer, {"second_drawer_mode": None, "second_drawer_no": "1"})
		self.assertEqual(self.opened_by((EUROS, 20)), (1,))
		self.assertEqual(self.opened_by((FRANCS, 20)), (1,))

	def test_a_printer_set_before_the_swap_existed_keeps_its_drawers(self):
		update_printer(self.printer, {"second_drawer_no": None})
		self.assertEqual(self.opened_by((EUROS, 20)), (2,))
		self.assertEqual(self.opened_by((FRANCS, 20)), (1,))

	def test_a_drawer_set_to_never_open_stays_shut_the_second_too(self):
		update_printer(self.printer, {"open_drawer": "Never"})
		self.assertEqual(self.opened_by((EUROS, 20), change=5), ())

	def test_a_drawer_set_to_always_open_opens_the_second_for_its_own_money_only(self):
		update_printer(self.printer, {"open_drawer": "Always"})
		self.assertEqual(self.opened_by((CARD, 20)), (1,))
		self.assertEqual(self.opened_by((EUROS, 20)), (1, 2))


class TestSecondDrawer(SecondDrawerCase):
	def test_a_sale_opens_each_of_its_drawers_once_and_writes_a_line_for_each(self):
		paid = sale("ACC-SINV-TEST-0201", (EUROS, 46.5), change=6.5)
		api.print_on_submit(paid)
		self.assertEqual(self.lines(paid.name), ["Drawer 1", "Drawer 2"])
		self.assertEqual(frappe.db.count(jobs.DOCTYPE, {"printer": self.printer}), 1, "one job asks for both")
		self.assertEqual(self.drawers_opened_by_the_receipt_of(paid), "")
		self.assertEqual(self.lines(paid.name), ["Drawer 1", "Drawer 2"], "the receipt printed later opens neither again")

	def test_the_receipt_of_a_sale_in_euros_opens_the_second_drawer(self):
		paid = sale("ACC-SINV-TEST-0202", (EUROS, 20))
		update_printer(self.printer, {"auto_print": 1})
		with patch.object(api, "get_receipt_markup", return_value="Receipt"):
			api.print_on_submit(paid)
		job = frappe.db.get_value(jobs.DOCTYPE, {"reference_name": paid.name}, ["open_drawer", "drawers"], as_dict=True)
		self.assertEqual((job.open_drawer, job.drawers), ("end", "2"))
		self.assertEqual(self.lines(paid.name), ["Drawer 2"])

	@needs_cputil
	def test_the_printer_is_sent_the_order_of_the_drawer_asked_for(self):
		row = get_printer(self.printer)
		for drawers, first, second in (((1,), True, False), ((2,), False, True), ((1, 2), True, True)):
			for when in ("start", "end"):
				with self.subTest(drawers=drawers, when=when):
					token = f"two-drawers-{when}-{'-'.join(map(str, drawers))}"
					jobs.enqueue(row, "", open_drawer=when, drawers=drawers, token=token)
					data = self.fetch(token).get_data()
					self.assertEqual(b"\x1b\x07" in data, first, "drawer 1: ESC BEL, then BEL")
					self.assertEqual(b"\x1a" in data, second, "drawer 2: SUB")
					self.assertNotIn(b"\x1bd", data, "no cut, so no paper")
					# ESC BEL n1 n2 sets the pulse, and cputil's n2 is 0x0A: a duration, not a line feed
					self.assertNotIn(b"\n", re.sub(rb"\x1b\x07..", b"", data, flags=re.DOTALL), "no line fed")

	@needs_cputil
	def test_a_receipt_keeps_its_paper_the_same_with_the_second_drawer(self):
		ticket = "Receipt\n[cut: feed; partial]"
		plain = render.render(ticket, STARPRNT)
		with_drawer = render.render(ticket, STARPRNT, drawer="end", drawers=(2,))
		self.assertEqual(with_drawer.count(b"\x1a"), 1)
		self.assertEqual(with_drawer.replace(b"\x1a", b""), plain, "the order is all that is added")

	@needs_cputil
	def test_the_answer_of_the_printer_completes_the_line_of_each_drawer(self):
		paid = sale("ACC-SINV-TEST-0203", (EUROS, 46.5), change=6.5)
		api.print_on_submit(paid)
		token = frappe.db.get_value(drawer.DOCTYPE, {"reference_name": paid.name}, "print_job")
		self.fetch(token)
		self.confirm(token)
		results = frappe.get_all(drawer.DOCTYPE, filters={"reference_name": paid.name}, pluck="result")
		self.assertEqual(results, ["Opened", "Opened"])

	def test_a_printer_that_takes_plain_text_only_is_said_not_to_have_opened_the_second_drawer(self):
		update_printer(self.printer, {"media_types": '["text/plain"]'})
		self.addCleanup(update_printer, self.printer, {"media_types": None})
		paid = sale("ACC-SINV-TEST-0204", (EUROS, 46.5), change=6.5)
		api.print_on_submit(paid)
		token = frappe.db.get_value(drawer.DOCTYPE, {"reference_name": paid.name}, "print_job")
		response = self.fetch(token, "text/plain")
		self.assertEqual(response.headers.get("X-Star-CashDrawer"), "start", "the header opens drawer 1")
		self.confirm(token)
		lines = frappe.get_all(
			drawer.DOCTYPE, filters={"reference_name": paid.name}, fields=["drawer", "result", "result_detail"], order_by="drawer"
		)
		self.assertEqual([(line.drawer, line.result) for line in lines], [("Drawer 1", "Opened"), ("Drawer 2", "Not opened")])
		self.assertTrue(lines[1].result_detail, "the line says why")

	def test_a_printer_that_renders_the_job_itself_is_told_of_the_second_drawer_only_in_the_job(self):
		update_printer(self.printer, {"media_types": '["text/vnd.star.markup"]'})
		self.addCleanup(update_printer, self.printer, {"media_types": None})
		jobs.enqueue(get_printer(self.printer), "Receipt", open_drawer="end", drawers=(2,), token="two-drawers-markup")
		response = self.fetch("two-drawers-markup", "text/vnd.star.markup")
		self.assertEqual(response.get_data(), b"Receipt[drawer: id 2]")
		self.assertIsNone(response.headers.get("X-Star-CashDrawer"), "that header opens drawer 1")

	@needs_cputil
	def test_the_second_drawer_never_opens_late(self):
		jobs.enqueue(get_printer(self.printer), "Receipt", open_drawer="end", drawers=(2,), token="two-drawers-late")
		frappe.db.set_value(jobs.DOCTYPE, {"job_token": "two-drawers-late"}, "creation", add_to_date(now_datetime(), minutes=-2))
		self.assertNotIn(b"\x1a", self.fetch("two-drawers-late").get_data())


class TestAReceiptPrintedLater(SecondDrawerCase):
	"""The printer of a till has its say when the sale is made. Its receipt printed later, from the history of the till or from
	the invoice, opens nothing: the customer has left (the screen test of 2026-12-23 saw both of the first two open a drawer)."""

	def test_a_sale_made_before_the_second_drawer_was_set_opens_none(self):
		update_printer(self.printer, {"second_drawer_mode": None})
		paid = sale("ACC-SINV-TEST-0205", (EUROS, 20))
		api.print_on_submit(paid)
		self.assertEqual(self.lines(paid.name), ["Drawer 1"])
		update_printer(self.printer, {"second_drawer_mode": EUROS})
		self.assertEqual(self.drawers_opened_by_the_receipt_of(paid), "")
		self.assertEqual(self.lines(paid.name), ["Drawer 1"])

	def test_a_sale_made_offline_opens_none(self):
		paid = sale("ACC-SINV-TEST-0206", (EUROS, 46.5), change=6.5)
		paid.flags.pos_next_offline_sync = True
		api.print_on_submit(paid)
		self.assertEqual(self.drawers_opened_by_the_receipt_of(paid), "")
		self.assertEqual(self.lines(paid.name), [])

	def test_a_printer_that_serves_no_till_opens_with_the_first_receipt_only(self):
		"""The desk's own point of sale: its printer is not told of the sale, the receipt is all it gets."""
		update_printer(self.printer, {"pos_profile": None, "second_drawer_mode": None})
		self.addCleanup(update_printer, self.printer, {"pos_profile": PROFILE})
		settings = frappe.db.get_single_value("CloudPRNT Settings", "default_printer")
		frappe.db.set_single_value("CloudPRNT Settings", "default_printer", self.printer)
		self.addCleanup(frappe.db.set_single_value, "CloudPRNT Settings", "default_printer", settings)
		paid = sale("ACC-SINV-TEST-0207", (EUROS, 20))
		api.print_on_submit(paid)
		self.assertEqual(self.lines(paid.name), [])
		self.assertEqual(self.drawers_opened_by_the_receipt_of(paid), "1")
		update_printer(self.printer, {"second_drawer_mode": EUROS})
		self.assertEqual(self.drawers_opened_by_the_receipt_of(paid), "", "it opened a drawer already")
		self.assertEqual(self.lines(paid.name), ["Drawer 1"])


class TestOpeningWithoutASale(SecondDrawerCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.seller = make_persona(SELLER)
		if HAS_POS_NEXT and not frappe.db.exists("POS Opening Shift", SHIFT):
			shift = frappe.new_doc("POS Opening Shift")
			shift.update({"name": SHIFT, "user": cls.seller, "pos_profile": PROFILE, "status": "Open", "docstatus": 1})
			shift.db_insert()
			frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		if HAS_POS_NEXT:
			frappe.db.delete("POS Opening Shift", {"name": SHIFT})
		super().tearDownClass()

	def drawer_asked(self, opening):
		line = frappe.db.get_value(drawer.DOCTYPE, opening, ["drawer", "print_job"], as_dict=True)
		return line.drawer, frappe.db.get_value(jobs.DOCTYPE, {"job_token": line.print_job}, "drawers")

	def test_a_cashier_opens_the_drawer_they_name(self):
		with as_role(SELLER):
			euros = drawer.open_from_till(PROFILE, "Give change", drawer_no=2)["opening"]
			francs = drawer.open_from_till(PROFILE, "Give change")["opening"]
		self.assertEqual(self.drawer_asked(euros), ("Drawer 2", "2"))
		self.assertEqual(self.drawer_asked(francs), ("Drawer 1", "1"), "the first one when none is named")

	# //// Neoffice — the swap of the two drawers (asked on 2026-12-26)
	def test_the_drawer_a_cashier_names_is_found_where_it_is_wired(self):
		"""The till names a drawer by the money it holds, 1 its own cash and 2 the other; the journal says the output opened."""
		update_printer(self.printer, {"second_drawer_no": "1"})
		with as_role(SELLER):
			euros = drawer.open_from_till(PROFILE, "Give change", drawer_no=2)["opening"]
			francs = drawer.open_from_till(PROFILE, "Give change")["opening"]
		self.assertEqual(self.drawer_asked(euros), ("Drawer 1", "1"))
		self.assertEqual(self.drawer_asked(francs), ("Drawer 2", "2"))

	def test_a_drawer_the_till_does_not_have_is_refused(self):
		with as_role(SELLER), self.assertRaises(frappe.ValidationError):
			drawer.open_from_till(PROFILE, "Give change", drawer_no=3)
		update_printer(self.printer, {"second_drawer_mode": None})
		with as_role(SELLER), self.assertRaises(frappe.ValidationError):
			drawer.open_from_till(PROFILE, "Give change", drawer_no=2)
		self.assertFalse(frappe.db.exists(jobs.DOCTYPE, {"printer": self.printer}))

	def test_whoever_sets_the_printers_tries_the_second_drawer_before_naming_it(self):
		update_printer(self.printer, {"second_drawer_mode": None})
		answer = api.open_cash_drawer(self.printer, drawer_no=2)
		self.assertEqual(frappe.db.get_value(jobs.DOCTYPE, {"job_token": answer["job_token"]}, "drawers"), "2")
		self.assertEqual(frappe.db.get_value(drawer.DOCTYPE, {"print_job": answer["job_token"]}, "drawer"), "Drawer 2")


class TestTillSetting(SecondDrawerCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.till = frappe.db.get_value("POS Profile", {}, "name")

	def setUp(self):
		super().setUp()
		if not self.till:
			self.skipTest("no POS Profile on this site")
		update_printer(self.printer, {"pos_profile": None, "second_drawer_mode": None})
		self.addCleanup(update_printer, self.printer, {"pos_profile": PROFILE})

	def test_a_till_says_it_has_no_second_drawer_until_it_is_given_one(self):
		with as_role("client_admin"):
			answer = till.set_till_printing(self.till, receipt_printer=self.printer)
			self.assertIsNone(answer["second_drawer_mode"])
			answer = till.set_till_printing(self.till, receipt_printer=self.printer, second_drawer_mode=EUROS)
			self.assertEqual(answer["second_drawer_mode"], EUROS)
			answer = till.set_till_printing(self.till, receipt_printer=self.printer, open_drawer="Always")
			self.assertEqual(answer["second_drawer_mode"], EUROS, "a save that does not speak of it leaves it")
			answer = till.set_till_printing(self.till, receipt_printer=self.printer, second_drawer_mode="")
			self.assertIsNone(answer["second_drawer_mode"])

	# //// Neoffice — the swap of the two drawers (asked on 2026-12-26)
	def test_a_till_says_which_drawer_holds_the_other_money_and_swaps_them(self):
		with as_role("client_admin"):
			answer = till.set_till_printing(self.till, receipt_printer=self.printer, second_drawer_mode=EUROS)
			self.assertEqual(answer["second_drawer_no"], 2, "the second, until a person says otherwise")
			answer = till.set_till_printing(self.till, receipt_printer=self.printer, second_drawer_no=1)
			self.assertEqual((answer["second_drawer_mode"], answer["second_drawer_no"]), (EUROS, 1))
			answer = till.set_till_printing(self.till, receipt_printer=self.printer, open_drawer="Always")
			self.assertEqual(answer["second_drawer_no"], 1, "a save that does not speak of it leaves it")
			answer = till.set_till_printing(self.till, receipt_printer=self.printer, second_drawer_no="7")
			self.assertEqual(answer["second_drawer_no"], 2, "a printer has two drawers")
			till.set_till_printing(self.till, receipt_printer=self.printer, second_drawer_no=1)
			till.set_till_printing(self.till, receipt_printer=None)
			answer = till.set_till_printing(self.till, receipt_printer=self.printer, second_drawer_mode=EUROS)
			self.assertEqual(answer["second_drawer_no"], 2, "a printer that comes back starts anew")

	def test_a_printer_that_leaves_the_till_leaves_its_second_drawer(self):
		with as_role("client_admin"):
			till.set_till_printing(self.till, receipt_printer=self.printer, second_drawer_mode=EUROS)
			answer = till.set_till_printing(self.till, receipt_printer=None)
		self.assertIsNone(answer["second_drawer_mode"])
		self.assertFalse(get_printer(self.printer).second_drawer_mode)
