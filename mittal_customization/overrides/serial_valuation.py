# Copyright (c) 2026, SAW India and contributors
# For license information, please see license.txt

"""Stop the serial number valuation reading across two vouchers that share a name.

A Sales Invoice and a Purchase Invoice can carry the same name on this site. Purchases
are named after the supplier's invoice number, and on a branch transfer the supplier is
another Mittal branch, so the number on the purchase is our own sales invoice number.
There are 270 such pairs, every one of them a branch transfer.

ERPNext values an outward serial from the rate it came in at, and leaves the voucher
being valued out of that lookup by name alone. Where the names collide the *other*
voucher's inward entry is left out as well, the serial is valued at nothing, and the
stock value difference on the sale is wrong -- and a repost repeats the mistake, because
it runs the same lookup.

Excluding the voucher by type as well as by name leaves only the voucher being valued out
of the lookup. Nothing else about the valuation changes.
"""

import frappe

PATCH_FLAG = "_mittal_voucher_type_aware"

# frappe runs before_request without a guard of its own, so anything raised here would
# answer every request on the site with an error, stock related or not. The patch is
# worth having but it is not worth the site for, so nothing below is allowed to raise.
_reported = False


def apply_patch(**kwargs):
	"""Put the voucher type aware lookup in place. Idempotent, and never raises.

	It is reached three ways because no single one covers every process:

	  - before_request and before_job, declared in hooks.py. Outside developer mode
	    frappe reads the hooks off the redis cache, so hooks.py itself is not imported
	    per process and a patch applied there alone would quietly never run.
	  - overrides/serial_and_batch_bundle.py imports this module, which covers bench
	    console, bench execute, migrate and the tests -- none of which raise a request
	    or a job, and which is how a repost gets run by hand.

	Whichever arrives first does the work and the rest return here.
	"""
	global _reported

	try:
		from erpnext.stock.serial_batch_bundle import SerialNoValuation

		if getattr(SerialNoValuation.get_inward_serial_no_entries, PATCH_FLAG, False):
			return

		SerialNoValuation.get_inward_serial_no_entries = get_inward_serial_no_entries
	except Exception:
		# erpnext mid-install, or the method moved under it in an upgrade. Leave the
		# core behaviour alone and say so once per process rather than on every request.
		if not _reported:
			_reported = True
			try:
				frappe.log_error(title="Mittal serial valuation patch not applied")
			except Exception:
				pass


def get_inward_serial_no_entries(self, serial_nos):
	"""ERPNext's own lookup, with the voucher excluded by type as well as by name."""
	from erpnext.stock.serial_batch_bundle import get_posted_before_sle_condition

	bundle_child = frappe.qb.DocType("Serial and Batch Entry")
	query = (
		frappe.qb.from_(bundle_child)
		.select(
			bundle_child.serial_no,
			bundle_child.warehouse,
			bundle_child.incoming_rate,
			bundle_child.posting_datetime,
			bundle_child.creation,
		)
		.where(
			(bundle_child.serial_no.isin(serial_nos))
			& (bundle_child.qty > 0)
			& (bundle_child.docstatus == 1)
			& (bundle_child.item_code == self.sle.item_code)
			& (bundle_child.is_cancelled == 0)
			& (bundle_child.type_of_transaction == "Inward")
			& (bundle_child.posting_datetime.isnotnull())
		)
	)

	if self.sle.voucher_no:
		voucher_type = self.sle.get("voucher_type")
		if voucher_type:
			# the same name under another doctype is a different voucher, so it stays in
			query = query.where(
				(bundle_child.voucher_no != self.sle.voucher_no)
				| (bundle_child.voucher_type != voucher_type)
			)
		else:
			query = query.where(bundle_child.voucher_no != self.sle.voucher_no)

	if self.sle.posting_datetime:
		query = query.where(get_posted_before_sle_condition(self.sle, bundle_child))

	return query.run(as_dict=True)


setattr(get_inward_serial_no_entries, PATCH_FLAG, True)

apply_patch()
