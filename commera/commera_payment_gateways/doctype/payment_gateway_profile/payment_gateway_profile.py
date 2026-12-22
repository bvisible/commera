# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import frappe
from bwh_payments_core.contract import PaymentGatewayBase
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint  # //// Neoffice — read by the mirror below

from commera.commera_payment_gateways.connectors import clear_available_payment_modes


class PaymentGatewayProfile(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		enabled: DF.Check
		gateway_settings: DF.Link | None
	# end: auto-generated types

	def validate(self):
		self.validate_gateway_settings_implement_contract()

	def validate_gateway_settings_implement_contract(self):
		if not self.gateway_settings:
			return
		if not isinstance(frappe.get_single(self.gateway_settings), PaymentGatewayBase):
			frappe.throw(
				_("{0} does not implement the payment gateway contract").format(
					frappe.bold(self.gateway_settings)
				)
			)

	def on_update(self):
		clear_available_payment_modes()
		# //// Neoffice — the settings' own `enabled` mirrors this switch; any path that moves one moves the other.
		self.mirror_into_settings()

	# //// Neoffice — added method (no upstream equivalent): written without a save, so no mandatory field stops it.
	def mirror_into_settings(self):
		if self.gateway_settings and frappe.get_meta(self.gateway_settings).has_field("enabled"):
			frappe.db.set_single_value(self.gateway_settings, "enabled", cint(self.enabled))

	def on_trash(self):
		clear_available_payment_modes()

	def after_rename(self, old_name: str, new_name: str, merge: bool = False):
		clear_available_payment_modes()

	def get_controller(self) -> PaymentGatewayBase:
		return frappe.get_single(self.gateway_settings)
