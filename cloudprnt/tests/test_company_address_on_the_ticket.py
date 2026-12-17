import unittest
from unittest import mock

import frappe

from cloudprnt.receipt_markup import _company_addresses


def run(rows, has_number):
	meta = mock.Mock()
	meta.has_field.return_value = has_number
	with mock.patch.object(frappe, "get_meta", return_value=meta), mock.patch.object(
		frappe, "get_all", return_value=[frappe._dict(r) for r in rows]
	) as get_all:
		return _company_addresses("Test Company"), get_all.call_args.kwargs["fields"]


ROW = {"address_line1": "Rte de Ferret", "address_line2": "", "pincode": "1944", "city": "La Fouly", "custom_house_number": "53"}


class TestCompanyAddressOnTheTicket(unittest.TestCase):
	def test_the_house_number_follows_the_street(self):
		lines, fields = run([ROW], True)
		self.assertEqual(lines, ["Rte de Ferret 53 1944 La Fouly"])
		self.assertIn("custom_house_number", fields)

	def test_a_site_without_the_field_does_not_ask_for_it(self):
		lines, fields = run([{k: v for k, v in ROW.items() if k != "custom_house_number"}], False)
		self.assertEqual(lines, ["Rte de Ferret 1944 La Fouly"])
		self.assertNotIn("custom_house_number", fields)

	def test_an_empty_number_adds_nothing(self):
		lines, _ = run([dict(ROW, custom_house_number=None)], True)
		self.assertEqual(lines, ["Rte de Ferret 1944 La Fouly"])
