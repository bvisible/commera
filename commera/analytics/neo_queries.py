# //// Neoffice — added file (no upstream equivalent)
"""The steps of the storefront funnel a visit went through."""

# A purchase went through the checkout, whether its page said so or not (a page left open, orders older than that
# event). Upstream counts the page alone: 2 checkouts for 148 purchases, and « Checkout completion 7400% ».
STAGES_REACHED_BY = {"purchase": ("purchase", "begin_checkout")}


def get_events_reaching(stage: str) -> list[str]:
	"""The events that say a visit went through `stage`: its own, and the ones that cannot happen without it."""
	return [
		stage,
		*(event for event, reached in STAGES_REACHED_BY.items() if stage in reached and event != stage),
	]
