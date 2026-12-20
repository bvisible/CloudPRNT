# //// Neoffice — added file (no upstream equivalent).
"""What the kitchen printed goes with the lines that move to another order of the table (a part of the ticket paid, NeoResto lot 1, asked on 20.12.2026).

A kitchen ticket is counted per order: the order the lines join has no ticket of its own, and the order they leave still holds the tickets that came
out for them. Without the carry the first would print them again at its next save, and the second would print them as taken back at its next save.
The suite builds the orders in memory and runs the real bookkeeping (`printed_quantities`, `on_kitchen_send`, `on_kitchen_move`) over a fake queue.
"""

import json

import frappe

from cloudprnt.kitchen_ticket import on_kitchen_move
from cloudprnt.tests.test_kitchen_cancel import CancelCase
from cloudprnt.tests.test_kitchen_copy import FakeQueue, an_order, line


class LedgerQueue(FakeQueue):
	"""The fake queue, and the rows `record_kitchen_rows` writes down without a ticket."""

	def __init__(self):
		super().__init__()
		self.ledger = []

	def record(self, reference_name, kitchen_rows, reference_doctype="Sales Invoice"):
		if not kitchen_rows:
			return
		self.ledger.append(frappe._dict(reference_name=reference_name, kitchen_rows=kitchen_rows))

	def printed(self, invoice):
		return super().printed(invoice) + [
			json.dumps(row.kitchen_rows) for row in self.ledger if row.reference_name == invoice
		]


class MoveCase(CancelCase):
	def setUp(self):
		super().setUp()
		self.queue = LedgerQueue()
		self.patch("cloudprnt.kitchen_ticket.jobs.enqueue", self.queue.enqueue)
		self.patch("cloudprnt.kitchen_ticket.jobs.record_kitchen_rows", self.queue.record)
		self.patch("cloudprnt.kitchen_ticket.printed_quantities", self.printed)
		# The table's order, sent whole: two steaks, a salad, a soup that is already delivered
		self.first = an_order(
			[
				line(item_name="Steak", qty=2),
				line(item_name="Salad", qty=1),
				line(item_name="Soup", kds_status="Delivered"),
			]
		)
		self.doc = self.first
		self.send()
		self.second = an_order([])

	def move(self, names_and_quantities, source=None, target=None):
		"""Move lines from `source` to `target` as `pos_next.restaurant.note_split.move_lines` does, then tell the printers."""
		source, target = source or self.first, target or self.second
		moved = []
		for name, qty in names_and_quantities:
			row = next(row for row in source.items if row.item_name == name)
			moved.append(frappe._dict({**row, "qty": qty}))
			if abs(row.qty - qty) < 0.00005:
				source.items.remove(row)
			else:
				row.qty -= qty
			target.items.append(moved[-1])
		on_kitchen_move(source.name, target.name, moved, list(source.items))
		return moved

	def sends(self, order):
		"""What a save of `order` prints now."""
		self.doc = order
		return self.send()

	def printed_of(self, order):
		return {key.split("|")[1]: qty for key, qty in self.printed(order.name).items() if qty}


class TestWhatTheKitchenPrintedGoesWithTheLines(MoveCase):
	def test_the_order_the_lines_join_prints_nothing_for_them(self):
		self.move([("Steak", 1), ("Soup", 1)])

		self.assertEqual(self.sends(self.second), [], "dishes that are cooking are not printed again")

	def test_the_order_the_lines_leave_cancels_nothing(self):
		self.move([("Steak", 1), ("Soup", 1)])

		self.assertEqual(self.sends(self.first), [], "dishes that moved are not dishes taken back")

	def test_each_order_holds_what_its_own_lines_say_was_printed(self):
		self.move([("Steak", 1), ("Soup", 1)])

		self.assertEqual(self.printed_of(self.first), {"Steak": 1, "Salad": 1})
		self.assertEqual(self.printed_of(self.second), {"Steak": 1, "Soup": 1})

	def test_a_dish_that_was_never_printed_carries_nothing_and_prints_at_its_new_order(
		self,
	):
		self.first.items.append(line(item_name="Steak", qty=1))
		# Three steaks on the order, two printed: moving two takes one printed unit and one that was never printed
		self.move([("Steak", 2)])

		self.assertEqual(self.printed_of(self.second), {"Steak": 1})
		jobs = self.sends(self.second)
		self.assertEqual(len(jobs), 1)
		self.assertIn("1 x Steak", jobs[0].markup, "the unit the kitchen never had comes out once")

	def test_nothing_is_written_down_for_a_dish_no_printer_made(self):
		self.first.items.append(
			line(item_name="Tiramisu", preparation_station="Pastry", kds_status="Waiting")
		)

		self.move([("Tiramisu", 1)])

		self.assertEqual(self.queue.ledger, [])

	def test_a_line_without_a_station_is_not_the_kitchens(self):
		self.first.items.append(line(item_name="Gift card", preparation_station=""))

		self.move([("Gift card", 1)])

		self.assertEqual(self.queue.ledger, [])


class TestTheWayBack(MoveCase):
	def test_the_lines_that_go_back_take_what_was_printed_with_them_and_the_note_that_is_gone_is_left_at_zero(self):
		self.move([("Steak", 1), ("Soup", 1)])

		self.give_everything_back()

		self.assertEqual(self.sends(self.first), [], "the whole meal is back and nothing is printed or cancelled")
		self.assertEqual(self.printed_of(self.first), {"Steak": 2, "Salad": 1, "Soup": 1})
		self.assertEqual(self.printed_of(self.second), {}, "nothing is left to count on an order that is gone")

	def test_an_order_made_again_under_the_name_of_a_deleted_one_starts_from_nothing(self):
		"""The till gives the name of a deleted order to the next one it makes: the lines ticked, a window closed unpaid, ticked again."""
		self.move([("Steak", 1), ("Soup", 1)])
		self.give_everything_back()
		again = an_order([])
		again.name = self.second.name

		self.move([("Steak", 1), ("Soup", 1)], target=again)

		self.assertEqual(self.printed_of(again), {"Steak": 1, "Soup": 1}, "what the first order printed counts once, not twice")
		self.assertEqual(self.sends(again), [], "paying it cancels nothing")
		self.assertEqual(self.sends(self.first), [])

	def test_a_part_given_back_while_the_other_note_stays_moves_the_count_both_ways(self):
		self.move([("Steak", 1), ("Soup", 1)])

		self.move([("Steak", 1)], source=self.second, target=self.first)

		self.assertEqual(self.printed_of(self.first), {"Steak": 2, "Salad": 1})
		self.assertEqual(self.printed_of(self.second), {"Soup": 1})
		self.assertEqual(self.sends(self.first), [])
		self.assertEqual(self.sends(self.second), [])

	def give_everything_back(self):
		"""The lines of the second note go back and the note is deleted: nothing stays on it."""
		moved = [frappe._dict(row) for row in self.second.items]
		self.first.items.extend(moved)
		self.second.items = []
		on_kitchen_move(self.second.name, self.first.name, moved, [])
