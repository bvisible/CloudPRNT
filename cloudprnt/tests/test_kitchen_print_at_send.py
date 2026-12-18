"""A station that prints nothing by itself (a restaurant's request, 18.12.2026: « imprimer de la cuisine, mais sans sortir les tickets par défaut »).

A preparation station set « print at send » off (POS Next field `print_at_send`, on by default) keeps its printer, so that the
button of its kitchen screen still prints a copy, but no ticket comes out when an order is sent, and no cancellation ticket when a
dish is taken back. A station that works on paper alone is the exception: its ticket is all the kitchen reads, so it always prints.
The suite builds the order and the printers in memory, as the ticket-per-family suite does.
"""

from unittest.mock import patch

from frappe.tests.utils import FrappeTestCase

from cloudprnt.kitchen_ticket import manual_print_stations
from cloudprnt.tests.test_kitchen_ticket_per_family import FamilyCase
from cloudprnt.till import _write_print_at_send


class PrintAtSendCase(FamilyCase):
	def setUp(self):
		super().setUp()
		self.paper = set()
		self.per_family = set()
		self.manual = {"Kitchen"}
		self.patch("cloudprnt.kitchen_ticket.manual_print_stations", lambda: self.manual)


class TestAStationThatPrintsOnRequestOnly(PrintAtSendCase):
	def test_nothing_comes_out_of_it_when_an_order_is_sent(self):
		jobs = self.send()

		self.assertEqual(self.kitchen(jobs), [])

	def test_the_other_station_still_prints_by_itself(self):
		jobs = self.send()

		bar = [job for job in jobs if job.printer == "Bar printer"]
		self.assertEqual(len(bar), 1)
		self.assertIn("1 x Wine", bar[0].markup)

	def test_nothing_is_written_down_as_printed_so_that_a_copy_on_request_still_has_its_dishes(self):
		self.send()

		self.assertEqual({key: qty for key, qty in self.printed(self.doc.name).items() if key.startswith("Kitchen|")}, {})

	def test_a_dish_taken_back_prints_no_cancellation_there(self):
		self.manual = set()
		self.send()
		self.manual = {"Kitchen"}
		self.doc.items = [item for item in self.doc.items if item.item_name != "Tiramisu"]

		jobs = self.send()

		self.assertEqual([job for job in jobs if job.printer == "Kitchen printer"], [])


class TestAStationThatPrintsAtSend(PrintAtSendCase):
	def test_it_prints_as_before_when_the_setting_is_on(self):
		self.manual = set()

		tickets = self.kitchen(self.send())

		self.assertEqual(len(tickets), 1)
		self.assertIn("1 x Soup", tickets[0].markup)


class TestWhichStationsPrintOnRequestOnly(FrappeTestCase):
	def stations(self, off, paper):
		with (
			patch("cloudprnt.kitchen_ticket.frappe.db.exists", return_value=True),
			patch("cloudprnt.kitchen_ticket.frappe.db.has_column", return_value=True),
			patch("cloudprnt.kitchen_ticket.frappe.get_all", return_value=list(off)) as get_all,
			patch("cloudprnt.kitchen_ticket.paper_only_stations", return_value=set(paper)),
		):
			result = manual_print_stations()
		self.assertEqual(get_all.call_args.kwargs["filters"], {"print_at_send": 0})
		return result

	def test_it_is_the_stations_set_off(self):
		self.assertEqual(self.stations(["Kitchen", "Bar"], []), {"Kitchen", "Bar"})

	def test_a_station_that_works_on_paper_alone_always_prints(self):
		self.assertEqual(self.stations(["Kitchen", "Bar"], ["Kitchen"]), {"Bar"})

	def test_it_is_nobody_when_pos_next_does_not_know_the_field(self):
		with (
			patch("cloudprnt.kitchen_ticket.frappe.db.exists", return_value=True),
			patch("cloudprnt.kitchen_ticket.frappe.db.has_column", return_value=False),
		):
			self.assertEqual(manual_print_stations(), set())


class TestWritingTheSetting(FrappeTestCase):
	def test_the_till_writes_one_or_zero_on_each_station_it_knows(self):
		with (
			patch("cloudprnt.till.frappe.db.exists", return_value=True),
			patch("cloudprnt.till.frappe.db.has_column", return_value=True),
			patch("cloudprnt.till.frappe.db.set_value") as set_value,
		):
			_write_print_at_send({"Kitchen": 0, "Bar": "1"})

		self.assertEqual(
			sorted(call.args for call in set_value.call_args_list),
			[
				("Preparation Station", "Bar", "print_at_send", 1),
				("Preparation Station", "Kitchen", "print_at_send", 0),
			],
		)

	def test_a_site_whose_pos_next_has_no_such_field_writes_nothing(self):
		with (
			patch("cloudprnt.till.frappe.db.exists", return_value=True),
			patch("cloudprnt.till.frappe.db.has_column", return_value=False),
			patch("cloudprnt.till.frappe.db.set_value") as set_value,
		):
			_write_print_at_send({"Kitchen": 0})

		set_value.assert_not_called()

	def test_a_value_that_is_not_zero_or_one_is_left_alone(self):
		with (
			patch("cloudprnt.till.frappe.db.exists", return_value=True),
			patch("cloudprnt.till.frappe.db.has_column", return_value=True),
			patch("cloudprnt.till.frappe.db.set_value") as set_value,
		):
			_write_print_at_send({"Kitchen": "x", "Bar": 7, "Pass": None})

		set_value.assert_not_called()

	def test_something_that_is_not_a_map_of_stations_writes_nothing(self):
		with (
			patch("cloudprnt.till.frappe.db.exists", return_value=True),
			patch("cloudprnt.till.frappe.db.has_column", return_value=True),
			patch("cloudprnt.till.frappe.db.set_value") as set_value,
		):
			_write_print_at_send(["Kitchen"])

		set_value.assert_not_called()
