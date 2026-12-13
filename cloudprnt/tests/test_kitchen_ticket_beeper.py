"""The beeper of an order on its kitchen ticket (NeoResto beepers, layer 1).

The restaurant hands a numbered beeper to the guest when the order is taken, and the kitchen calls that number when the order leaves. The ticket
therefore says it under the table's name, as big as the table, so that the cook reads which beeper to call. An order without a beeper, a ticket
of dishes taken back and a number that is no number print as the ticket always did. The suite builds the order in memory, as the other ticket
suites do."""

from frappe.tests.utils import FrappeTestCase

from cloudprnt.kitchen_ticket import get_kitchen_ticket_markup
from cloudprnt.tests.test_kitchen_copy import an_order, line


def meal(beeper=None, covers=None):
	doc = an_order([line(item_name="Soup", qty=1, service_family="Starter"), line(item_name="Steak", qty=1, service_family="Main")])
	if beeper is not None:
		doc.restaurant_beeper = beeper
	if covers is not None:
		doc.restaurant_covers = covers
	return doc


def kitchen_ticket(doc, **options):
	return get_kitchen_ticket_markup(doc, "Kitchen", doc.items, **options)


class TestTheBeeperOnTheTicket(FrappeTestCase):
	def test_the_beeper_is_under_the_table_and_above_the_dishes(self):
		markup = kitchen_ticket(meal(beeper=12))

		self.assertIn("Beeper 12", markup)
		self.assertLess(markup.index("Table 5"), markup.index("Beeper 12"))
		self.assertLess(markup.index("Beeper 12"), markup.index("Soup"))

	def test_it_stands_before_the_people_seated(self):
		markup = kitchen_ticket(meal(beeper=7, covers=3))

		self.assertLess(markup.index("Beeper 7"), markup.index("3 people"))

	def test_it_is_as_big_as_the_table(self):
		markup = kitchen_ticket(meal(beeper=12))
		table_line = next(row for row in markup.splitlines() if "Table 5" in row)
		beeper_line = next(row for row in markup.splitlines() if "Beeper 12" in row)

		self.assertEqual(table_line.replace("Table 5", ""), beeper_line.replace("Beeper 12", ""))

	def test_an_order_without_a_beeper_prints_as_it_did(self):
		for beeper in (None, 0, "", "0"):
			with self.subTest(beeper=beeper):
				doc = meal()
				doc.restaurant_beeper = beeper

				self.assertNotIn("Beeper", kitchen_ticket(doc))

	def test_a_ticket_of_dishes_taken_back_does_not_name_the_beeper(self):
		self.assertNotIn("Beeper", kitchen_ticket(meal(beeper=12), cancelled=True))

	def test_an_addition_to_the_order_names_it_too(self):
		markup = kitchen_ticket(meal(beeper=12), addition=True)

		self.assertIn("Beeper 12", markup)
		self.assertLess(markup.index("ADDITION"), markup.index("Beeper 12"))

	def test_a_number_as_text_is_read_as_the_number(self):
		self.assertIn("Beeper 4", kitchen_ticket(meal(beeper="4")))

	def test_a_text_that_is_no_number_prints_no_beeper(self):
		self.assertNotIn("Beeper", kitchen_ticket(meal(beeper="abc")))
