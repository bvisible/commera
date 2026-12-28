# //// Neoffice — added file (no upstream equivalent)
"""A takeover wrote a price for the gift card in the list of the tills, which no longer asked its amount: one still as it wrote it
goes back to what it was (former_shop.py). The search held the price of the list: it is built again with the card's amounts."""

from commera.commera_loyalty import card_price, sales
from commera.search import build
from commera.webshop_catalog import former_shop, migration


def execute():
	journal = migration.get_journal()
	if journal.get("gift_card_prices") or journal.get("settings_rows", {}).get("gift_card_price"):
		_removed, items = former_shop.give_back_card_prices(journal)
		card_price.withdraw_former_cards(items)  # the merchant may have changed his card since
		migration.save_journal(journal)
	if sales.get_card_item():
		build.enqueue_full_rebuild(deduplicate=True)
