# //// Neoffice — added file (no upstream equivalent). The tests of a gateway the shop does not offer register it.
"""Razorpay, Telr, Tabby and M-Pesa are commented out of `payment_connectors`; their code stays, and so do its tests."""

from unittest.mock import patch

from commera.commera_payment_gateways.connectors import clear_available_payment_modes
from commera.plugins import providers

UPSTREAM_GATEWAYS = (
	"Razorpay Gateway Settings",
	"Stripe Gateway Settings",
	"Telr Gateway Settings",
	"Tabby Gateway Settings",
	"Mpesa Gateway Settings",
)
HIDDEN_GATEWAYS = (
	"Razorpay Gateway Settings",
	"Telr Gateway Settings",
	"Tabby Gateway Settings",
	"Mpesa Gateway Settings",
)


def register_hidden_gateways(add_cleanup) -> None:
	"""Register the four gateways until `add_cleanup` runs (`self.addCleanup` or `cls.addClassCleanup`)."""
	declared = providers.get_declared_doctypes

	def with_hidden(kind: str) -> list[str]:
		names = list(declared(kind))
		if kind != "payment_connectors":
			return names
		# Upstream's order, which its tests read: the built-in gateways first.
		first = [name for name in UPSTREAM_GATEWAYS if name in names or name in HIDDEN_GATEWAYS]
		return first + [name for name in names if name not in first]

	patcher = patch.object(providers, "get_declared_doctypes", with_hidden)
	patcher.start()
	clear_available_payment_modes()
	# Cleanups run last in, first out: the registry is restored, then the cached list is dropped.
	add_cleanup(clear_available_payment_modes)
	add_cleanup(patcher.stop)
