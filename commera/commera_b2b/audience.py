# //// Neoffice — added file (no upstream equivalent). Which payment methods a buyer is offered.
"""commera_hooks["payment_methods"]: a method is offered where its own rules let it (method_rules.py)."""

from commera.commera_b2b.method_rules import is_offered
from commera.commera_b2b.method_rules import is_reseller as is_reseller  # b2b/settings.py reads it from here
from commera.core import is_cod


def filter_methods_by_audience(quotation, methods: list[str]) -> list[str]:
	return [method for method in methods if is_cod(method) or is_offered(quotation, method)]
