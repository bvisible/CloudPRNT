# //// Neoffice — added file (no upstream equivalent)
"""A guest's menu is ONE line on the paper the till prints (gastro menus, layer 1, 13.12.2026).

The till keeps one line per dish in its cart (the dishes leave the kitchen at different courses) and tags the lines of one
guest's menu with the same `menu_group`. The customer's paper shows the menu once: its name and price, the dishes beneath
without a price. That holds for the provisional ticket (the one a table gets before it pays) and for the paid receipt.
The kitchen ticket is not concerned: it prints the dishes.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from cloudprnt.provisional_ticket import _clean_line, get_provisional_ticket_markup
from cloudprnt.receipt_markup import get_receipt_markup
from cloudprnt.tests import test_provisional_ticket as ticket_tests
from cloudprnt.tests import test_receipt_markup as receipt_tests

row = frappe._dict
chf = ticket_tests.chf


def tasting_menu(group, soup="Tomato soup", dessert="Fruit salad", price=98.0, **values):
	"""The two lines of one guest's tasting menu, as the till tags them: the price sits on the first one."""
	return [
		row(
			item_code="STEAK",
			item_name=soup,
			qty=1,
			rate=price,
			price_list_rate=price,
			amount=price,
			net_amount=round(price / 1.081, 2),
			menu_group=group,
			posa_special_instructions="[Tasting menu] Starter",
			**values,
		),
		row(
			item_code="BREAD",
			item_name=dessert,
			qty=1,
			rate=0,
			price_list_rate=0,
			amount=0,
			net_amount=0,
			menu_group=group,
			posa_special_instructions="[Tasting menu] Dessert",
		),
	]


class TestTheTicketFoldsAMenu(FrappeTestCase):
	def markup(self, items):
		with patch("cloudprnt.labels.label_of", ticket_tests.read_labels):
			return get_provisional_ticket_markup(ticket_tests.written_order(items=items))

	def test_each_guests_menu_is_one_line_with_its_dishes_beneath(self):
		drink = row(item_code="WINE", item_name="House red", qty=1, amount=8.0, net_amount=7.40)
		markup = self.markup(
			[
				*tasting_menu("g1"),
				*tasting_menu("g2", soup="Goat cheese salad"),
				drink,
			]
		)
		self.assertEqual(markup.count(f"[column: left 1 x Tasting menu; right {chf(98)}]"), 2, "one line per guest")
		for dish in ("Tomato soup", "Fruit salad", "Goat cheese salad"):
			self.assertIn(f"\n   {dish}\n", markup, f"{dish} is under its menu")
			self.assertNotIn(f"x {dish};", markup, f"{dish} has no line of its own")
		self.assertNotIn("Starter", markup, "the course tag of a dish is not printed as a remark")
		self.assertNotIn("Dessert", markup)
		self.assertLess(markup.index("Tomato soup"), markup.index("Goat cheese salad"), "the menus keep their order")
		self.assertLess(markup.index("Goat cheese salad"), markup.index("House red"), "a line out of a menu keeps its place")
		self.assertIn(f"[column: left 1 x House red; right {chf(8)}]", markup)

	def test_a_line_that_is_no_menu_is_untouched(self):
		markup = self.markup(ticket_tests.written_order().items)
		self.assertIn(f"[column: left 2 x Steak (rare); right {chf(77)}]", markup)
		self.assertNotIn(frappe._("Menu"), markup)

	def test_a_menu_with_no_name_in_its_lines_is_called_menu(self):
		items = tasting_menu("g1")
		for item in items:
			item.posa_special_instructions = ""
		markup = self.markup(items)
		self.assertIn(f"[column: left 1 x {frappe._('Menu')}; right {chf(98)}]", markup)

	def test_a_menu_offered_charges_nothing_and_says_so(self):
		items = tasting_menu("g1", posa_is_offered=1)
		markup = self.markup(items)
		self.assertIn("[column: left 1 x Tasting menu; right " + chf(0) + "]", markup)
		self.assertIn(f"   {frappe._('Offered', context='Given for free')}", markup)

	def test_the_group_of_a_line_is_kept_as_a_text(self):
		line = _clean_line({"item_code": "STEAK", "menu_group": "k3x9q2m7ab"})
		self.assertEqual(line["menu_group"], "k3x9q2m7ab")
		self.assertEqual(_clean_line({"item_code": "STEAK", "menu_group": 17})["menu_group"], "17")


class TestTheReceiptFoldsAMenu(FrappeTestCase):
	def test_the_paid_receipt_shows_a_menu_once(self):
		doc = receipt_tests.sale()
		doc.items = [
			*tasting_menu("g1"),
			row(item_code="ESP", item_name="Espresso", qty=2, rate=4.5, amount=9.0, net_amount=8.33),
		]
		markup = get_receipt_markup(doc)
		self.assertIn("[bold: on]Tasting menu[bold: off]", markup)
		self.assertIn(f"[column: left 1 x {chf(98)}; right {chf(98)}]", markup)
		for dish in ("Tomato soup", "Fruit salad"):
			self.assertIn(f"\n   {dish}\n", markup)
			self.assertNotIn(f"{dish} (", markup, "a dish of a menu carries no code")
		self.assertIn(f"[column: left 2 x {chf(4.5)}; right {chf(9)}]", markup, "a line out of a menu is as it was")
		self.assertIn("[bold: on]Espresso (ESP)[bold: off]", markup, "a line out of a menu keeps its name and code")


class TestTheTillsPaperFoldsAMenu(ticket_tests.RealTill):
	def test_the_printed_job_shows_each_menu_once_and_the_total_is_unchanged(self):
		def menu(group, soup):
			return [
				self.line(
					self.steak, 1, 98, item_name=soup, menu_group=group, posa_special_instructions="[Tasting menu] Starter"
				),
				self.line(
					self.food, 1, 0, item_name="Fruit salad", menu_group=group, posa_special_instructions="[Tasting menu] Dessert"
				),
			]

		order = self.order([*menu("g1", "Tomato soup"), *menu("g2", "Goat cheese salad"), self.line(self.wine, 1, 8)])
		_answer, job = self.printed(order)
		data = job.job_data
		self.assertEqual(data.count(f"[column: left 1 x Tasting menu; right {chf(98)}]"), 2, data)
		self.assertIn("\n   Tomato soup\n", data)
		self.assertIn("\n   Goat cheese salad\n", data)
		self.assertNotIn("x Tomato soup", data)
		self.assertNotIn("Starter", data)
		priced = self.priced(order)
		self.assertIn(f"[column: left {frappe._('Total')}:; right {chf(priced.rounded_total or priced.grand_total)}]", data)


class TestADishThatCostsMoreThanTheMenu(FrappeTestCase):
	"""Layer 3 of the gastro menus (13.12.2026): a dish with a supplement says so beside its name, on every paper.

	The supplement is already in the price of the menu's line (it sits on the dish's own line, which the till sums);
	the paper only names it."""

	def markup(self, items):
		with patch("cloudprnt.labels.label_of", ticket_tests.read_labels):
			return get_provisional_ticket_markup(ticket_tests.written_order(items=items))

	def test_the_ticket_names_what_the_dish_costs_more_and_charges_the_sum(self):
		markup = self.markup(tasting_menu("g1", price=110, menu_supplement=12))
		self.assertIn(f"[column: left 1 x Tasting menu; right {chf(110)}]", markup)
		self.assertIn(f"\n   Tomato soup (+{chf(12)})\n", markup)
		self.assertIn("\n   Fruit salad\n", markup, "a dish that costs no more is as it was")

	def test_the_paid_receipt_names_it_too(self):
		doc = receipt_tests.sale()
		doc.items = tasting_menu("g1", price=110, menu_supplement=12)
		markup = get_receipt_markup(doc)
		self.assertIn(f"[column: left 1 x {chf(110)}; right {chf(110)}]", markup)
		self.assertIn(f"\n   Tomato soup (+{chf(12)})\n", markup)
		self.assertIn("\n   Fruit salad\n", markup)

	def test_a_menu_with_no_supplement_prints_as_it_did(self):
		self.assertNotIn("(+", self.markup(tasting_menu("g1")))

	def test_a_negative_or_empty_supplement_is_not_printed(self):
		self.assertNotIn("(+", self.markup(tasting_menu("g1", menu_supplement=-5)))
		self.assertNotIn("(+", self.markup(tasting_menu("g1", menu_supplement=0)))
		self.assertNotIn("(+", self.markup(tasting_menu("g1", menu_supplement=None)))

	def test_the_supplement_of_a_line_is_kept_as_a_number(self):
		self.assertEqual(_clean_line({"item_code": "STEAK", "menu_supplement": "12.5"})["menu_supplement"], 12.5)
		self.assertEqual(_clean_line({"item_code": "STEAK", "menu_supplement": 9})["menu_supplement"], 9)
		with self.assertRaises(frappe.ValidationError):
			_clean_line({"item_code": "STEAK", "menu_supplement": "much"})


class TestTheTillsPaperNamesTheSupplement(ticket_tests.RealTill):
	def test_the_printed_job_names_what_a_dish_costs_more(self):
		order = self.order(
			[
				self.line(
					self.steak,
					1,
					110,
					item_name="Tomato soup",
					menu_group="g1",
					menu_supplement=12,
					posa_special_instructions="[Tasting menu] Starter",
				),
				self.line(
					self.food, 1, 0, item_name="Fruit salad", menu_group="g1", posa_special_instructions="[Tasting menu] Dessert"
				),
			]
		)
		_answer, job = self.printed(order)
		data = job.job_data
		self.assertIn(f"[column: left 1 x Tasting menu; right {chf(110)}]", data)
		self.assertIn(f"\n   Tomato soup (+{chf(12)})\n", data)
