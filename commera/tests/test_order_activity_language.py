# //// Neoffice — added file (no upstream equivalent): the activity of an order in a shop that is not in English.
import json
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.orders.packages import read_fulfilment_events

SHIPPED_AT, DELIVERED_AT = "2026-12-20 09:00:00", "2026-12-22 14:00:00"
PARCEL = {
	"id": "DN-1",
	"no": 1,
	"status": "delivered",
	"lines": [{"qty": 1}],
	"created_at": SHIPPED_AT,
	"fulfilled_at": SHIPPED_AT,
	"delivered_at": DELIVERED_AT,
	"tracking": None,
}


def logged(name: str, text: str, icon: str, at: str):
	return frappe._dict(name=name, content=json.dumps({"text": text, "icon": icon}), creation=at)


class TestOrderActivityLanguage(IntegrationTestCase):
	def read(self, *rows) -> list[str]:
		order = frappe._dict(
			name="SO-1",
			creation="2026-12-19 08:00:00",
			currency="CHF",
			grand_total=10,
			disable_rounded_total=1,
		)
		events = read_fulfilment_events("SO-1", order, [], [PARCEL], logged_rows=list(rows))
		return sorted(
			event["icon"] for event in events if event["icon"] in ("lucide-truck", "lucide-circle-check")
		)

	def test_a_step_logged_in_french_is_not_told_a_second_time(self):
		icons = self.read(
			logged("a", "Colis 1 marqué comme expédié · 1 unité", "lucide-truck", SHIPPED_AT),
			logged("b", "Colis 1 marqué comme livré", "lucide-circle-check", DELIVERED_AT),
		)

		self.assertEqual(icons, ["lucide-circle-check", "lucide-truck"])

	def test_an_order_shipped_before_the_log_still_tells_its_steps(self):
		note = logged("c", "Commande confirmée pour Marie", "lucide-phone", SHIPPED_AT)

		self.assertEqual(self.read(note), ["lucide-circle-check", "lucide-truck"])

	def test_a_payment_is_told_with_the_words_of_the_shop(self):
		french = {"Bank transfer": "Virement"}
		payment = {"id": "PE-1", "at": SHIPPED_AT, "amount": 10, "method": "Bank transfer"}
		for mode in ("On Account", "Wallee"):
			order = frappe._dict(name="SO-1", creation=SHIPPED_AT, currency="CHF", grand_total=10)
			order.update(custom_ecommerce_payment_mode=mode, disable_rounded_total=1)
			with (
				self.subTest(mode=mode),
				patch(
					"commera.commera_b2b.method_display._",
					lambda text, *args, **kwargs: french.get(text, text),
				),
			):
				events = read_fulfilment_events("SO-1", order, [payment], [], logged_rows=[])
				told = next(event["text"] for event in events if event["id"] == "pay:PE-1")
				self.assertTrue(told.endswith("· Virement"), told)
