"""What a till reads of a printer in trouble (asked on 2026-12-27): off, out of paper, its cover open, the cable of its cash
drawer pulled out.

The printer says all of it at each poll. A drawer that was plugged in once is remembered: a till that never had one is told
nothing of a drawer, and a till whose drawer is no longer plugged in is told at once.
"""

from unittest.mock import patch

import frappe
from frappe.tests.roles import as_role
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, now_datetime

from cloudprnt import render, till
from cloudprnt.cloudprnt.doctype.cloudprnt_settings.cloudprnt_settings import pair_printer
from cloudprnt.printers import SILENT_AFTER_SECONDS, get_printer, update_printer
from cloudprnt.tests.test_protocol import DRAWER_WIRED, MAC, PAPER_EMPTY, READY, poll

PROFILE = "_Test CloudPRNT Trouble"
#: What a printer with no drawer says without paper (read on ours on 2026-12-27)
PAPER_EMPTY_WITHOUT_A_DRAWER = "2f c 8 0 0 c 0 0 0 0 0 0 0 0 0"
#: What Star's cputil answers for each status, so that these tests need no cputil (it runs on linux x86-64 only)
DECODED = {
	READY: {"Online": True, "Detail": {}},
	DRAWER_WIRED: {"Online": True, "Detail": {"ExternalDevive1Connected": True}},
	PAPER_EMPTY: {"Online": False, "PaperEmpty": True, "Detail": {"ExternalDevive1Connected": True}},
	PAPER_EMPTY_WITHOUT_A_DRAWER: {"Online": False, "PaperEmpty": True, "Detail": {}},
}


class TestThePrinterInTrouble(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.printer = pair_printer(label="_Test CloudPRNT trouble")["printer"]
		cls.user = get_printer(cls.printer).device_user
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		settings = frappe.get_doc("CloudPRNT Settings")
		settings.set("printers", [row for row in settings.printers if row.name != cls.printer])
		if settings.default_printer == cls.printer:
			settings.default_printer = None
		settings.save()
		frappe.db.delete("CloudPRNT Print Queue", {"printer": cls.printer})
		frappe.delete_doc("User", cls.user, force=True, ignore_permissions=True)
		frappe.db.commit()
		super().tearDownClass()

	def setUp(self):
		frappe.cache().delete_keys("cloudprnt_")
		update_printer(
			self.printer,
			{"mac_address": MAC, "pos_profile": PROFILE, "drawer_connected": 0, "drawer_seen": 0, "last_seen": now_datetime()},
		)

	def says(self, *statuses):
		"""The printer polls once with each of these statuses."""
		with patch.object(render, "decode_status", side_effect=DECODED.get):
			for status in statuses:
				poll(self.user, status=status)

	def read(self):
		"""The till's receipt printer, as the till reads it."""
		answer = till.get_till_printing(PROFILE)
		return next(row for row in answer["printers"] if row["name"] == answer["receipt_printer"])

	def test_a_printer_that_never_had_a_drawer_says_nothing_of_one(self):
		self.says(READY)
		self.assertEqual((self.read()["drawer_connected"], self.read()["drawer_seen"]), (0, 0))

	def test_the_till_knows_that_the_cable_of_its_drawer_was_pulled_out(self):
		self.says(DRAWER_WIRED)
		self.assertEqual((self.read()["drawer_connected"], self.read()["drawer_seen"]), (1, 1))
		self.says(READY)
		self.assertEqual((self.read()["drawer_connected"], self.read()["drawer_seen"]), (0, 1))

	def test_a_drawer_that_was_there_before_this_was_remembered_counts_too(self):
		update_printer(self.printer, {"drawer_connected": 1})  # written by the version before, which kept nothing more
		self.says(READY)
		self.assertEqual((self.read()["drawer_connected"], self.read()["drawer_seen"]), (0, 1))

	def test_a_settings_form_opened_before_the_drawer_was_seen_does_not_forget_it(self):
		update_printer(self.printer, {"pos_profile": None})  # that till is a name only: the form would look for it
		form = frappe.get_doc("CloudPRNT Settings")
		self.says(DRAWER_WIRED)
		form.save()
		self.assertEqual(get_printer(self.printer).drawer_seen, 1)

	def test_a_drawer_taken_away_for_good_is_forgotten_until_one_is_plugged_in_again(self):
		self.says(DRAWER_WIRED, READY)
		till.forget_the_drawer(self.printer)
		self.assertEqual((self.read()["drawer_connected"], self.read()["drawer_seen"]), (0, 0))
		self.says(READY, PAPER_EMPTY_WITHOUT_A_DRAWER, READY)
		self.assertEqual(self.read()["drawer_seen"], 0)
		self.says(DRAWER_WIRED, READY)
		self.assertEqual((self.read()["drawer_connected"], self.read()["drawer_seen"]), (0, 1))

	def test_only_who_sets_the_printers_says_that_the_drawer_was_taken_away(self):
		self.says(DRAWER_WIRED, READY)
		# The cashier of a till is POS Next's, and this app also runs without it
		with as_role("sales_user"):
			self.assertRaises(frappe.PermissionError, till.forget_the_drawer, self.printer)
		self.assertEqual(self.read()["drawer_seen"], 1)
		with as_role("client_admin"):
			till.forget_the_drawer(self.printer)
		self.assertEqual(self.read()["drawer_seen"], 0)

	def test_a_printer_that_was_removed_meanwhile_is_said_so(self):
		self.assertRaises(frappe.ValidationError, till.forget_the_drawer, "no-such-row")

	def test_the_till_knows_that_there_is_no_paper(self):
		self.says(DRAWER_WIRED, PAPER_EMPTY)
		printer = self.read()
		self.assertEqual((printer["online"], printer["paper_empty"], printer["cover_open"]), (1, 1, 0))

	def test_a_printer_silent_for_two_minutes_reads_off_without_waiting_for_the_scheduled_check(self):
		self.says(READY)
		self.assertEqual(self.read()["online"], 1)
		update_printer(self.printer, {"last_seen": add_to_date(now_datetime(), seconds=-SILENT_AFTER_SECONDS - 5)})
		self.assertEqual(self.read()["online"], 0)
