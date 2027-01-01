# //// Neoffice — added file (no upstream equivalent)
"""The paper goods come back with (orders/return_papers.py): who gets a label, who a slip, who may open it, and what the
e-mail of the answer says. Swiss Post is a fake here: no label is ever ordered."""

from io import BytesIO
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import frappe
from frappe.translate import print_language
from frappe.utils import add_days, add_to_date, getdate
from pypdf import PdfReader

from commera.emails import notifications
from commera.orders import return_papers
from commera.orders.access import get_order_link, set_order_access_key
from commera.orders.return_requests import ACCEPTED, DOCTYPE, REFUSED, get_label_kind
from commera.orders.store_returns import describe_requests
from commera.platform.store_config import get_store_company
from commera.shipping import swiss_post
from commera.storefront.access import get_store_name
from commera.tests.test_admin_orders import COMPANY, make_test_sales_order
from commera.tests.test_return_requests import ReturnCase
from commera.tests.test_swiss_post_label import IDENT_CODE, FakeSwissPost, make_pdf

BUYER, STREET, PLACE = "Lou Berger", "Chemin du Modèle 12", "1003 Exempleville"
STORE_STREET, STORE_PLACE = "Rue du Modèle 1", "1000 Exempleville"


class FakeReturns(FakeSwissPost):
	"""It makes return labels too."""

	def __init__(self):
		super().__init__()
		self.returns = []

	def save_return_licence(self, account, licence):
		self.accounts[swiss_post.PARCEL][0]["return_licence"] = "".join(filter(str.isdigit, licence))[-8:]
		return self.accounts[swiss_post.PARCEL][0]["return_licence"]

	def make_return_label(self, account, reference, buyer, store, size, *, buyer_pays=False):
		if self.refusal:
			return self.refusal
		sides = {"buyer": buyer, "store": store, "buyer_pays": buyer_pays}
		self.returns.append({"account": account, "reference": reference, "size": size, **sides})
		return {
			"success": True,
			"tracking_number": str(int(IDENT_CODE) + len(self.returns) - 1),
			"pdf": make_pdf(reference),
			"message": "",
			"reason": "",
		}


class PaperCase(ReturnCase):
	"""A Swiss store with an account at Swiss Post, and a request it has accepted."""

	def setUp(self):
		self.company = get_store_company()
		for company in {self.company, COMPANY}:  # cleaned after the rollback of `ReturnCase`
			self.addCleanup(frappe.clear_document_cache, "Company", company)
		super().setUp()
		self.post = FakeReturns()
		self.enterContext(swiss_post.use_swiss_post(self.post))
		for company in {self.company, self.order.company}:
			frappe.db.set_value("Company", company, "country", swiss_post.HOME_COUNTRY)
			frappe.clear_document_cache("Company", company)
		self.home = self.make_address(BUYER, STREET, PLACE, Customer=self.order.customer)
		self.note.db_set("shipping_address_name", self.home)
		store = self.make_address(self.company, STORE_STREET, STORE_PLACE, Company=self.order.company)
		# A company of the test site may have an address already: this one is its own here.
		self.enterContext(patch.object(return_papers, "get_default_address", return_value=store))
		self.set_store(custom_return_label="None", custom_return_label_file=None, custom_no_return_in_store=0)
		self.last_day = add_days(getdate(), 20)

	def make_address(self, title, street, place, country=swiss_post.HOME_COUNTRY, **links):
		pincode, city = place.split(" ", 1)
		address = {
			"doctype": "Address",
			"address_title": title,
			"address_type": "Shipping",
			"address_line1": street,
			"pincode": pincode,
			"city": city,
			"country": country,
			"links": [{"link_doctype": doctype, "link_name": name} for doctype, name in links.items()],
		}
		return frappe.get_doc(address).insert(ignore_permissions=True).name

	def accept(self, **values):
		self.ask(qty=1)
		frappe.set_user("Administrator")
		request = self.get_request()
		request.db_set({"status": ACCEPTED, "send_back_by": self.last_day, **values})
		return request

	def accept_with_a_label(self):
		request = self.accept(paid_by="Shop", label_kind="Swiss Post")
		return_papers.prepare(request)
		return request

	def attach_own_label(self, content, name="our-return-label.pdf"):
		file = frappe.get_doc(
			{"doctype": "File", "file_name": name, "is_private": 1, "content": content}
		).insert(ignore_permissions=True)
		self.set_store(custom_return_label_file=file.file_url)

	def get_labels(self, request):
		return frappe.get_all(
			"File",
			filters={"attached_to_doctype": DOCTYPE, "attached_to_name": request.name},
			fields=["file_url", "is_private", "attached_to_field"],
		)

	def open(self, request, user=None, key=None):
		frappe.set_user(user or self.shopper)
		self.enterContext(patch.object(frappe.local, "response", frappe._dict()))
		return_papers.download(request.name, key)
		return frappe.local.response


class TestTheLabel(PaperCase):
	def test_the_store_pays_a_label_from_the_buyer_to_itself(self):
		request = self.accept_with_a_label()

		[asked] = self.post.returns
		self.assertEqual((asked["account"], asked["reference"], asked["size"]), ("Shop", request.name, "A6"))
		self.assertFalse(asked["buyer_pays"])
		for side, street, place in (("buyer", STREET, PLACE), ("store", STORE_STREET, STORE_PLACE)):
			address = asked[side]
			line = f"{address['address_line1']} {address['custom_house_number']}".strip()
			self.assertEqual((line, f"{address['pincode']} {address['city']}"), (street, place))
		self.assertIn(BUYER, (asked["buyer"]["name1"], asked["buyer"]["name2"]))
		self.assertEqual(asked["store"]["name1"], get_store_name())
		[file] = self.get_labels(request)
		self.assertEqual((file.is_private, file.attached_to_field), (1, "label_url"))
		kept = frappe.db.get_value(DOCTYPE, request.name, ["label_number", "label_url"])
		self.assertEqual(kept, (IDENT_CODE, file.file_url))
		self.assertEqual(request.label_url, file.file_url)

	def test_a_second_call_orders_no_second_label(self):
		request = self.accept(paid_by="Shop", label_kind="Swiss Post")
		stale = frappe.get_doc(DOCTYPE, request.name)
		return_papers.prepare(request)
		return_papers.prepare(request)
		return_papers.prepare(stale)

		self.assertEqual(len(self.post.returns), 1)
		self.assertEqual(len(self.get_labels(request)), 1)
		self.assertEqual(stale.label_url, request.label_url)

	def test_a_refusal_says_why_and_leaves_the_slip(self):
		request = self.accept(paid_by="Shop", label_kind="Swiss Post")
		self.post.refusal = {"success": False, "reason": "The franking licence is not authorised"}

		with self.assertRaisesRegex(return_papers.LabelRefused, "The franking licence is not authorised"):
			return_papers.prepare(request)
		self.assertEqual(self.get_labels(request), [])
		self.assertFalse(frappe.db.get_value(DOCTYPE, request.name, "label_url"))
		paper = return_papers.describe(request)
		self.assertEqual(paper["kind"], "slip")
		self.assertEqual(
			paper["steps"][-1],
			"Pay the postage and keep the receipt: we pay it back to you.",
			"the store pays",
		)
		self.assertNotIn("yours to pay", " ".join(paper["steps"]))

	def test_no_label_is_asked_when_the_store_gives_none(self):
		for paid_by in ("Customer", "Shop"):
			with self.subTest(paid_by):
				return_papers.prepare(frappe._dict({"name": "RET", "label_kind": "None", "paid_by": paid_by}))
		self.assertEqual(self.post.returns, [])

	def test_a_buyer_who_pays_gets_a_label_to_pay_at_the_counter(self):
		self.post.save_return_licence("Shop", "99.01.000567")
		request = self.accept(paid_by="Customer", label_kind="Swiss Post")
		return_papers.prepare(request)

		[asked] = self.post.returns
		self.assertTrue(asked["buyer_pays"])
		paper = return_papers.describe(request)
		self.assertEqual((paper["kind"], paper["detail"]), ("label", "Swiss Post, to pay at the counter"))
		self.assertEqual(
			paper["steps"][-1], "Pay at the counter: CHF 1.50 less than the usual price with this label."
		)
		self.assertTrue(self.open(request).filecontent)

	def test_a_parcel_that_comes_from_abroad_gets_no_swiss_label(self):
		abroad = self.make_address(BUYER, "Rue du Modèle 3", "74000 Exempleville", "France")
		self.note.db_set("shipping_address_name", abroad)
		request = self.accept(paid_by="Shop", label_kind="Swiss Post")
		self.assertRaises(return_papers.LabelRefused, return_papers.prepare, request)
		self.assertEqual(self.post.returns, [])

	def test_the_stores_own_label_is_copied_on_the_request(self):
		content = make_pdf("Our own label")
		self.attach_own_label(content)
		request = self.accept(paid_by="Shop", label_kind="Own label")
		return_papers.prepare(request)

		self.assertEqual(self.post.returns, [])
		self.assertFalse(request.label_number)
		self.assertEqual(self.open(request).filecontent, content)
		self.assertEqual(return_papers.describe(request)["kind"], "label")

	def test_an_own_label_that_is_not_there_is_said(self):
		request = self.accept(paid_by="Shop", label_kind="Own label")
		self.assertRaises(return_papers.LabelRefused, return_papers.prepare, request)
		self.attach_own_label(b"Not a PDF at all", "our-return-label.txt")
		self.assertRaises(return_papers.LabelRefused, return_papers.prepare, request)


class TestTheChoicesOfTheStore(PaperCase):
	def test_a_label_the_buyer_pays_takes_a_licence_of_its_own(self):
		self.assertEqual(return_papers.get_label_choices("Customer"), ["None"])
		self.post.save_return_licence("Shop", "99.01.000567")
		self.assertEqual(return_papers.get_label_choices("Customer"), ["Swiss Post", "None"])
		self.attach_own_label(make_pdf("Our own label"))
		self.assertEqual(
			return_papers.get_label_choices("Customer"), ["Swiss Post", "None"], "the store's own is prepaid"
		)

	def test_each_side_has_the_label_the_store_chose_for_it(self):
		self.post.save_return_licence("Shop", "99.01.000567")
		self.set_store(custom_return_label="None", custom_buyer_return_label="Swiss Post")
		self.assertEqual([get_label_kind(side) for side in ("Shop", "Customer")], ["None", "Swiss Post"])
		self.set_store(custom_return_label="Swiss Post", custom_buyer_return_label="None")
		self.assertEqual([get_label_kind(side) for side in ("Shop", "Customer")], ["Swiss Post", "None"])

	def test_a_store_offers_what_it_can_really_give(self):
		self.assertEqual(return_papers.get_label_choices(), ["Swiss Post", "None"])
		self.attach_own_label(make_pdf("Our own label"))
		self.assertEqual(return_papers.get_label_choices(), ["Swiss Post", "Own label", "None"])
		self.post.accounts[swiss_post.PARCEL] = []
		self.assertEqual(return_papers.get_label_choices(), ["Own label", "None"])
		self.assertTrue(return_papers.is_swiss_post_offered())
		self.assertFalse(return_papers.is_swiss_post_linked())

	def test_swiss_post_is_for_a_store_in_switzerland(self):
		frappe.db.set_value("Company", self.company, "country", "France")
		frappe.clear_document_cache("Company", self.company)
		self.assertFalse(return_papers.is_swiss_post_offered())
		self.assertEqual(return_papers.get_label_choices(), ["None"])


class TestWhoOpensIt(PaperCase):
	def assert_closed(self, request, **who):
		with self.assertRaises(frappe.DoesNotExistError):
			self.open(request, **who)

	def test_the_buyer_opens_the_label_and_nobody_else(self):
		request = self.accept_with_a_label()
		response = self.open(request)
		self.assertEqual((response.type, response.filename), ("pdf", f"{request.name}.pdf"))
		self.assertEqual(PdfReader(BytesIO(response.filecontent)).metadata.title, request.name)
		for user in (self.other, "Guest"):
			with self.subTest(user):
				self.assert_closed(request, user=user)
				self.assert_closed(request, user=user, key="not-the-key")

	def test_the_link_of_the_order_opens_it_until_the_last_day(self):
		request = self.accept_with_a_label()
		key = set_order_access_key(self.order)
		self.assertTrue(self.open(request, user="Guest", key=key).filecontent)

		self.set_store(guest_order_link_days=5)
		self.order.db_set("custom_order_access_key_issued_on", add_to_date(None, days=-10))
		self.assertTrue(
			self.open(request, user="Guest", key=key).filecontent, "older than the link's own days"
		)
		request.db_set("send_back_by", add_days(getdate(), -1))
		self.assert_closed(request, user="Guest", key=key)
		self.assertTrue(self.open(request).filecontent, "the buyer, signed in, still opens it")

	def test_a_request_the_store_did_not_accept_has_no_paper(self):
		self.ask(qty=1)
		request = self.get_request()
		self.assert_closed(request)
		request.db_set("status", REFUSED)
		self.assert_closed(request)
		self.assert_closed(frappe._dict(name="RET-0000-00000"))


class TestTheSlip(PaperCase):
	def read(self, request):
		"""Its text without a space: a long number may be cut at the end of a line."""
		reader = PdfReader(BytesIO(self.open(request).filecontent))
		return reader, "".join(reader.pages[0].extract_text().split())

	def test_it_is_one_a4_page_with_everything_the_store_needs(self):
		request = self.accept()
		reader, text = self.read(request)

		self.assertEqual(len(reader.pages), 1)
		box = reader.pages[0].mediabox
		self.assertEqual([round(float(side) * 25.4 / 72) for side in (box.width, box.height)], [210, 297])
		item = request.items[0]
		with print_language(
			frappe.db.get_value("Sales Order", self.order.name, "language") or frappe.local.lang
		):
			last_day = return_papers.say_last_day(request)
		for expected in (
			self.order.name,
			request.name,
			get_store_name(),
			*(STORE_STREET, STORE_PLACE, BUYER, STREET, PLACE),
			*(item.item_name, item.reason),
			last_day,
		):
			with self.subTest(expected):
				self.assertIn("".join(expected.split()), text)

	def test_it_is_drawn_each_time_and_kept_nowhere(self):
		request = self.accept()
		self.read(request)
		self.assertEqual(self.get_labels(request), [])
		self.assertFalse(frappe.db.get_value(DOCTYPE, request.name, "label_url"))

	def test_what_a_buyer_wrote_is_text_and_never_markup(self):
		request = self.accept()
		request.items[0].db_set("reason", "<b>Too small</b> & <img src=x>")
		self.assertIn("<b>Toosmall</b>&<imgsrc=x>", self.read(request)[1])

	def test_the_number_is_a_code_128(self):
		code = return_papers.draw_barcode("RET-2026-00012")
		self.assertEqual(code["bars"][0], (0, 2), "every start code opens with a bar of two")
		self.assertEqual(sum(code["bars"][-1]), code["width"], "the stop code ends on a bar")
		self.assertEqual((code["width"] - 13) % 11, 0, "eleven units a sign, thirteen for the last")
		self.assertNotEqual(code["bars"], return_papers.draw_barcode("RET-2026-00013")["bars"])


class TestWhatThePageShows(PaperCase):
	def test_a_label_and_its_steps(self):
		request = self.accept_with_a_label()
		paper = return_papers.describe(request)
		self.assertEqual((paper["kind"], paper["title"]), ("label", "Your return label"))
		self.assertEqual(paper["detail"], "Swiss Post, paid by the shop")
		self.assertEqual(len(paper["steps"]), 3)
		self.assertIn(return_papers.say_last_day(request), paper["steps"][-1])
		self.assertEqual(paper["address"][-2:], [STORE_STREET, STORE_PLACE])

	def test_a_slip_says_where_it_goes_and_who_pays(self):
		paper = return_papers.describe(self.accept(paid_by="Customer"))
		self.assertEqual((paper["kind"], paper["title"]), ("slip", "Your return slip"))
		self.assertIn(f"{STORE_STREET}, {STORE_PLACE}. The postage is yours to pay.", paper["steps"][1])

	def test_the_link_carries_the_key_only_when_it_is_given(self):
		request = self.accept()
		for key, expected in ((None, {}), ("a-key", {"key": ["a-key"]})):
			with self.subTest(key):
				url = urlsplit(return_papers.describe(request, key)["url"])
				self.assertEqual(url.path, f"/api/method/{return_papers.DOWNLOAD_METHOD}")
				self.assertEqual(parse_qs(url.query), {"name": [request.name], **expected})

	def test_a_buyer_abroad_reads_the_country(self):
		abroad = self.make_address(BUYER, "Rue du Modèle 3", "74000 Exempleville", "France")
		self.note.db_set("shipping_address_name", abroad)
		self.assertEqual(return_papers.describe(self.accept())["address"][-1], swiss_post.HOME_COUNTRY)

	def test_a_store_that_takes_nothing_over_the_counter_does_not_offer_it(self):
		self.assertEqual(return_papers.get_in_store_address(), f"{STORE_STREET}, {STORE_PLACE}")
		self.set_store(custom_no_return_in_store=1)
		self.assertIsNone(return_papers.get_in_store_address())
		self.assertEqual(return_papers.read_store_address(), f"{STORE_STREET}, {STORE_PLACE}")


class TestTheEmail(PaperCase):
	def write(self, request, exchange=None):
		"""The page a buyer receives, its request read as the store left it."""
		order = frappe.get_doc("Sales Order", self.order.name)
		asked = frappe._dict(request.as_dict(), lines=request.items, exchange=exchange)
		context = notifications.get_order_context(order)
		with patch("commera.orders.return_papers.read_requests", return_value=[asked]):
			notifications.add_answered_return_context(context, order, {"return_request": request.name})
		return notifications.render_customer_email("return_accepted", {**context, "language": "en"})["html"]

	def make_swap(self, **values):
		code = self.item_code
		swap = {"item_code": code, "wanted": code, "from_label": None, "to_label": None, "is_same": True}
		return {"items": [{**swap, "is_size": False, "qty": 1, **values}]}

	def test_a_refund_with_a_label(self):
		html = self.write(self.accept_with_a_label())
		for expected in (
			"Your return is accepted.",
			"Sending it back is free.",
			"Download my label",
			"Stick the label on the parcel.",
			f"Or bring it back to the shop: {STORE_STREET}, {STORE_PLACE}.",
		):
			with self.subTest(expected):
				self.assertIn(expected, html)
		self.assertNotIn("postage", html)

	def test_a_refund_with_a_label_the_buyer_pays(self):
		self.post.save_return_licence("Shop", "99.01.000567")
		request = self.accept(paid_by="Customer", label_kind="Swiss Post")
		return_papers.prepare(request)
		html = self.write(request)
		for expected in ("Download my label", "Pay at the counter: CHF 1.50 less than the usual price"):
			with self.subTest(expected):
				self.assertIn(expected, html)
		self.assertNotIn("Sending it back is free.", html)

	def test_a_refund_the_buyer_sends_at_their_own_cost(self):
		self.set_store(custom_no_return_in_store=1)
		html = self.write(self.accept(paid_by="Customer"))
		for expected in (
			"Download the return slip",
			"Put the slip in the parcel.",
			"The postage is yours to pay.",
		):
			with self.subTest(expected):
				self.assertIn(expected, html)
		for absent in ("Sending it back is free.", "Or bring it back to the shop"):
			self.assertNotIn(absent, html)

	def test_an_exchange_for_the_same_item(self):
		request = self.accept(paid_by="Shop", label_kind="Swiss Post", wish="Exchange")
		return_papers.prepare(request)
		html = self.write(request, self.make_swap())
		for expected in (
			"Your exchange is accepted.",
			"Exchanged for the same item, new",
		):
			with self.subTest(expected):
				self.assertIn(expected, html)
		self.assertNotIn("We refund you", html)

	def test_an_exchange_for_another_size(self):
		swap = self.make_swap(wanted="Another", from_label="M", to_label="L", is_same=False, is_size=True)
		request = self.accept(paid_by="Customer", wish="Exchange")
		html = self.write(request, swap)
		for expected in (
			"Size L is reserved for you. It leaves as soon as size M is back.",
			", size M",
			"Exchanged for size L, same price",
			"Download the return slip",
		):
			with self.subTest(expected):
				self.assertIn(expected, html)
		request.db_set("exchange_leaves", "At once")
		self.assertIn("The new item leaves now", self.write(request, swap))

	def test_it_greets_by_the_name_of_the_contact_and_never_by_a_word_of_the_customer_s(self):
		request = self.accept()
		contact = frappe.get_doc(
			{
				"doctype": "Contact",
				"first_name": "Simone",
				"last_name": "Vuille",
				"salutation": self.make_title(),
			}
		).insert(ignore_permissions=True)
		self.order.db_set({"customer_name": "Vuille Simone", "contact_person": contact.name})
		self.assertIn("Hello Mrs Example Vuille,<br>", self.write(request))
		contact.db_set("salutation", None)
		self.assertIn("Hello Simone Vuille,<br>", self.write(request))
		contact.db_set("last_name", None)
		self.assertIn("Hello,<br>", self.write(request))
		email = f"{frappe.generate_hash(length=8)}@example.com"
		names = {"first_name": "Simone", "last_name": "Vuille"}
		user = frappe.get_doc({"doctype": "User", "email": email, "send_welcome_email": 0, **names})
		user.insert(ignore_permissions=True)
		self.order.db_set({"contact_person": None, "contact_email": email})
		self.assertIn("Hello Simone Vuille,<br>", self.write(request))
		self.order.db_set("contact_email", None)
		html = self.write(request)
		self.assertIn("Hello,<br>", html)
		self.assertNotIn("Vuille,", html)

	def test_the_e_mail_and_the_slip_say_the_reason_in_the_language_of_the_buyer(self):
		request = self.accept()
		reason = request.items[0].reason
		with patch.object(
			return_papers, "_", lambda text, **_context: "Trop petit" if text == reason else text
		):
			self.assertIn(">Trop petit</p>", self.write(request))
			self.assertEqual(return_papers.read_slip_items(request)[0]["reason"], "Trop petit")

	def make_title(self):
		title = "Mrs Example"
		if not frappe.db.exists("Salutation", title):
			frappe.get_doc({"doctype": "Salutation", "salutation": title}).insert(ignore_permissions=True)
		return title

	def test_an_item_bears_the_name_it_is_sold_under(self):
		"""The ERP names a size « Linen apron-M-SAG »: that is no word for a buyer, nor for the merchant who answers."""
		request = self.accept(paid_by="Customer", wish="Exchange")
		frappe.db.set_value("Item", self.item_code, "variant_of", self.make_model("Linen apron"))
		labels = {self.item_code: "M, Sage"}
		swap = self.make_swap(wanted="Another", from_label="M", to_label="L", is_same=False, is_size=True)
		with patch.object(notifications, "get_variant_labels", return_value=labels):
			self.assertIn(">Linen apron, Sage, size M</p>", self.write(request, swap))
			[line] = return_papers.read_slip_items(request)
		self.assertEqual(line["title"], "Linen apron, M, Sage")
		[told] = describe_requests(self.order.name)["open"]
		self.assertEqual(told["lines"][0]["title"], "Linen apron")

	def make_model(self, name):
		model = frappe.copy_doc(frappe.get_doc("Item", self.item_code))
		model.update({"item_code": f"{self.item_code}-model", "item_name": name})
		return model.insert(ignore_permissions=True).name

	def test_the_button_is_as_wide_as_the_goods(self):
		button = self.write(self.accept()).split("Download the return slip")[0].rsplit("<a ", 1)[1]
		self.assertIn("display:block", button)

	def write_a_refusal(self, request, exchange=None, **values):
		request.update({"status": REFUSED, **values})
		order = frappe.get_doc("Sales Order", self.order.name)
		order.contact_person = None
		asked = frappe._dict(request.as_dict(), lines=request.items, exchange=exchange)
		context = notifications.get_order_context(order)
		with patch("commera.orders.return_papers.read_requests", return_value=[asked]):
			notifications.add_answered_return_context(context, order, {"return_request": request.name})
		return notifications.render_customer_email("return_refused", {**context, "language": "en"})["html"]

	def test_a_refusal_says_why_after_the_same_greeting(self):
		html = self.write_a_refusal(self.accept(answer="The seal is broken."), send_back_by=None)
		self.assertIn("We cannot accept this return.", html)
		self.assertIn("Hello,<br>The seal is broken.", html)

	def test_a_return_accepted_then_refused_is_closed_and_does_not_say_why_by_itself(self):
		"""Nothing came back, or it came back worn: only the store's words say which."""
		html = self.write_a_refusal(self.accept(answer="The item was worn."))
		self.assertIn("Your return is closed.", html)
		self.assertIn("Nothing is refunded for it.", html)
		self.assertIn("The item was worn.", html)
		self.assertIn("What you were to send back", html)
		for untrue in ("We cannot accept", "return conditions", "not received"):
			self.assertNotIn(untrue, html)

	def test_a_closed_exchange_asks_for_the_money_of_the_new_item(self):  # role-check: ok the scenery
		"""It said « we cannot accept this return, please keep the item », and not a word of the order to pay."""
		new = make_test_sales_order("Shopping Cart")
		set_order_access_key(new)
		request = self.accept(wish="Exchange", answer="We waited a month.")
		html = self.write_a_refusal(request, self.make_swap() | {"order": new.name, "due": 64.85})
		self.assertIn("Your exchange is closed.", html)
		self.assertIn(f"order {new.name} is now to be paid", html)
		self.assertIn("64.85", html)
		self.assertIn("We waited a month.", html)
		self.assertIn(get_order_link(new).replace("&", "&amp;"), html)

	def test_an_exchange_closed_before_the_new_item_left_asks_for_nothing(self):
		html = self.write_a_refusal(self.accept(wish="Exchange"))
		self.assertIn("What you were to receive in exchange is not sent.", html)
		self.assertNotIn("to be paid", html)

	def test_a_closed_exchange_already_paid_asks_for_nothing(self):  # role-check: ok the scenery
		new = make_test_sales_order("Shopping Cart")
		html = self.write_a_refusal(
			self.accept(wish="Exchange"), self.make_swap() | {"order": new.name, "due": 0.0}
		)
		self.assertIn(f"Nothing is left to pay for order {new.name}.", html)
		self.assertNotIn("is not sent", html)

	def test_the_words_of_the_store_are_text(self):
		request = self.accept(answer="Sorry for the <b>cup</b>.")
		self.assertIn("Sorry for the &lt;b&gt;cup&lt;/b&gt;.", self.write(request))

	def test_the_button_opens_the_paper_for_a_buyer_who_is_not_signed_in(self):
		request = self.accept_with_a_label()
		self.write(request)
		key = frappe.db.get_value("Sales Order", self.order.name, "custom_order_access_key")
		link = return_papers.get_download_url(request.name, key)
		self.assertIn(link.replace("&", "&amp;"), self.write(request))
		self.assertTrue(self.open(request, user="Guest", key=key).filecontent)

	def test_a_refusal_shows_no_paper(self):
		request = self.accept()
		request.db_set({"status": REFUSED, "send_back_by": None})
		order = frappe.get_doc("Sales Order", self.order.name)
		context = notifications.get_order_context(order)
		notifications.add_answered_return_context(context, order, {"return_request": request.name})
		self.assertEqual(set(context["asked"]), {"name", "answer", "items", "greeting", "closed"})
		self.assertIsNone(context["asked"]["closed"])
		self.assertEqual(len(context["asked"]["items"]), 1)
