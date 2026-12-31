"""A printer paired from the desk connects with no MAC address typed: the site asks it for its credentials.

A Star printer sends its user name and password only after a 401. The site used to challenge only a printer whose
MAC address a row already held, and a row made by « Add a printer » has none until its printer signs in: the printer
polled for ever without credentials (2026-12-17, 182 polls). The person who adds a printer plays this: the client's
administrator pairs it, the printer polls, then answers the challenge with the credentials it was given.
Administrator only prepares the scenery.
"""

from unittest import mock

import frappe
from frappe.tests.roles import as_role
from frappe.tests.utils import FrappeTestCase

from cloudprnt import printers
from cloudprnt.cloudprnt.doctype.cloudprnt_settings import cloudprnt_settings
from cloudprnt.printers import SETTINGS, get_printer
from cloudprnt.tests.test_printer_pairing import signed_in_printer_request

MAC = "00:11:62:AA:30:01"


def anonymous_poll(mac):
	"""What a Star printer sends first: its poll with no Authorization header."""
	from types import SimpleNamespace
	import json

	from werkzeug.test import EnvironBuilder
	from werkzeug.wrappers import Request

	from cloudprnt import protocol

	builder = EnvironBuilder(
		method="POST",
		path="/cloudprnt",
		data=json.dumps({"printerMAC": mac, "statusCode": "200 OK", "clientType": "Star mC-Print3"}),
		content_type="application/json",
		environ_base={"REMOTE_ADDR": "192.0.2.30"},
	)
	frappe.local.request = Request(builder.get_environ())
	frappe.local.request_ip = "192.0.2.30"
	frappe.set_user("Guest")
	login_manager = getattr(frappe.local, "login_manager", None)
	frappe.local.login_manager = SimpleNamespace(user="Guest")
	try:
		return protocol.serve()
	finally:
		frappe.local.login_manager = login_manager
		frappe.set_user("Administrator")


class TestANewPrinterIsAskedForItsCredentials(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.rows = []

	def tearDown(self):
		frappe.set_user("Administrator")
		if self.rows:
			settings = frappe.get_doc(SETTINGS)
			settings.set("printers", [row for row in settings.printers if row.name not in self.rows])
			if settings.default_printer in self.rows:
				settings.default_printer = None
			settings.save()
			from cloudprnt import devices

			for name in self.rows:
				if frappe.db.exists("User", devices.account_of(name)):
					frappe.delete_doc("User", devices.account_of(name), force=True, ignore_permissions=True)
		frappe.db.commit()

	def pair(self):
		with as_role("client_admin"):
			credentials = cloudprnt_settings.pair_printer(label="_Test CloudPRNT new till")
		self.rows.append(credentials["printer"])
		return credentials

	def test_a_printer_nobody_knows_is_challenged_while_a_row_waits_for_its_printer(self):
		credentials = self.pair()
		self.assertFalse(get_printer(credentials["printer"]).mac_address, "the new row has no MAC yet")
		answer = anonymous_poll(MAC)
		self.assertEqual(answer.status_code, 401)
		self.assertEqual(answer.headers.get("WWW-Authenticate"), 'Basic realm="CloudPRNT"')

	def test_it_answers_the_challenge_and_its_row_takes_its_address(self):
		credentials = self.pair()
		user, answer = signed_in_printer_request(
			credentials["user"], credentials["password"], "POST", body={"printerMAC": MAC, "statusCode": "200 OK"}
		)
		self.assertEqual(answer.status_code, 200)
		self.assertEqual(user, f"printer-{credentials['printer']}@cloudprnt.localhost".lower())
		self.assertEqual(get_printer(credentials["printer"]).mac_address, MAC)

	def test_a_printer_nobody_knows_is_only_noted_when_no_row_waits_for_it(self):
		with mock.patch.object(printers, "a_row_waits_for_its_printer", return_value=False):
			answer = anonymous_poll(MAC)
		self.assertEqual(answer.status_code, 200)
		self.assertIn(b"jobReady", answer.get_data())
