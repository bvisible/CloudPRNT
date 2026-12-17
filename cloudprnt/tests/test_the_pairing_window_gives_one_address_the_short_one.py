"""The window that pairs a printer gives ONE server address, the short one a printer can ask its settings file from.

On 2026-12-17 the window gave /api/method/cloudprnt.protocol.serve while printers had always been set up with
/cloudprnt, so a person met two addresses for one thing. An instant-printing printer asks the folder of its address
for cloudprnt-setting.json; nginx serves that file at the site root, next to /cloudprnt only.
"""

import frappe
from frappe.tests.utils import FrappeTestCase

from cloudprnt import devices
from cloudprnt.cloudprnt.doctype.cloudprnt_settings import cloudprnt_settings


class TestThePairingWindowGivesOneAddress(FrappeTestCase):
	def test_the_address_a_printer_is_given_is_the_short_one(self):
		url = devices.server_url()
		self.assertEqual(url, frappe.utils.get_url("/cloudprnt"))
		self.assertNotIn("/api/method", url)

	def test_the_command_run_from_the_network_carries_the_same_address(self):
		credentials = {"url": devices.server_url(), "user": "key", "password": "secret"}
		command = cloudprnt_settings.setup_command(credentials)
		self.assertIn(f"--url '{frappe.utils.get_url('/cloudprnt')}'", command)
		self.assertNotIn("/api/method", command.split("--url", 1)[1])

	def test_the_long_address_is_still_the_one_the_short_one_leads_to(self):
		# The server_configs file of the devops tool rewrites /cloudprnt to this path: the two must not drift apart.
		self.assertEqual(devices.PROTOCOL_PATH, "/api/method/cloudprnt.protocol.serve")
