"""The default printer goes with its row: a deleted printer no longer leaves its name in « Default Printer ».

The client's administrator deletes the printer that was the default, then adds another one. The field used to keep the
name of the deleted row: the next save answered « Default Printer: <name> » could not be found, and the field could not
be cleared by hand (it was a link to a row of a table, which a client account may neither search nor open). The person
who acts is the client's administrator; Administrator only prepares the scenery.
"""

import frappe
from frappe.tests.roles import as_role
from frappe.tests.utils import FrappeTestCase

from cloudprnt.printers import SETTINGS


def settings_doc():
	return frappe.get_doc(SETTINGS)


class TestTheDefaultPrinterGoesWithItsRow(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.before = settings_doc().default_printer
		self.rows = []

	def tearDown(self):
		frappe.set_user("Administrator")
		settings = settings_doc()
		settings.set("printers", [row for row in settings.printers if row.name not in self.rows])
		settings.default_printer = self.before if self.before in {row.name for row in settings.printers} else None
		settings.save()
		frappe.db.commit()

	def add_printer(self, label, make_default=False):
		"""The scenery: a printer row in the settings, made the default or not."""
		settings = settings_doc()
		settings.append("printers", {"label": label})
		settings.save()
		name = settings.printers[-1].name
		self.rows.append(name)
		if make_default:
			settings.default_printer = name
			settings.save()
		return name

	def delete_row_as_the_clients_administrator(self, name):
		with as_role("client_admin"):
			settings = settings_doc()
			settings.set("printers", [row for row in settings.printers if row.name != name])
			settings.save()

	def test_deleting_the_default_printer_empties_the_default(self):
		name = self.add_printer("_Test CP default", make_default=True)
		self.assertEqual(settings_doc().default_printer, name)
		self.delete_row_as_the_clients_administrator(name)
		self.assertFalse(settings_doc().default_printer, "the default kept the name of the row that was deleted")

	def test_a_name_left_behind_by_an_older_save_is_dropped_and_the_next_printer_can_be_added(self):
		name = self.add_printer("_Test CP gone", make_default=True)
		self.delete_row_as_the_clients_administrator(name)
		frappe.db.set_single_value(SETTINGS, "default_printer", name)  # what an instance that deleted a printer holds
		with as_role("client_admin"):
			settings = settings_doc()
			settings.append("printers", {"label": "_Test CP next"})
			settings.save()
		self.rows.append(settings_doc().printers[-1].name)
		self.assertFalse(settings_doc().default_printer, "the stale name is gone")
		self.assertIn("_Test CP next", [row.label for row in settings_doc().printers])

	def test_deleting_another_printer_keeps_the_default(self):
		default = self.add_printer("_Test CP kept", make_default=True)
		other = self.add_printer("_Test CP other")
		self.delete_row_as_the_clients_administrator(other)
		self.assertEqual(settings_doc().default_printer, default)
