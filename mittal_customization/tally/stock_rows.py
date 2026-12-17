# Copyright (c) 2026, SAW India and contributors
# For license information, please see license.txt

"""The purchases figure for the Tally format trading account.

Stock is kept on perpetual inventory, so each sale posts its own cost of goods sold and
the ledger holds no purchase account. Tally prints a trading account instead: opening
stock and purchases on the debit side, closing stock on the credit side. Purchases are
therefore derived from the inventory identity

	opening stock + purchases - closing stock = cost of goods sold

so the figure is the net value brought into stock for the period. Branch transfers fall
out of it on their own, because a transfer leaves the total stock value unchanged.

Gross profit is the same whichever way the trading account is written, so the statement
still ties to the general ledger. Opening and closing stock come from the stock ledger
(ifrs_reporting.stock_balance_rows) and are shared with the display rows.
"""

import frappe
from frappe.utils import cint, flt, getdate

from ifrs_reporting.stock_balance_rows import get_stock_balance_values

from mittal_customization.tally.config import COGS_GROUP


@frappe.whitelist()
def get_purchase_values(filters, periods, row=None):
	filters = frappe.parse_json(filters) if isinstance(filters, str) else filters
	periods = frappe.parse_json(periods) if isinstance(periods, str) else periods

	opening = get_stock_balance_values(filters, periods, "opening")
	closing = get_stock_balance_values(filters, periods, "closing")
	cogs = get_cogs_movements(filters, periods)

	return [flt(c) + flt(cl) - flt(op) for c, cl, op in zip(cogs, closing, opening)]


def get_cogs_movements(filters, periods):
	"""What the cost of goods sold accounts moved by, period for period.

	Accumulated columns are read from the start of the report, the same way the engine
	accumulates an account row, so the derived purchases line stays in step with the
	rest of the statement.
	"""
	company = filters.get("company")
	accounts = frappe.get_all(
		"Account", filters={"company": company, "tally_group": COGS_GROUP}, pluck="name"
	)

	if not accounts or not periods:
		return [0.0] * len(periods)

	report_start = getdate(periods[0].get("from_date"))
	accumulated = cint(filters.get("accumulated_values"))
	values = []

	for period in periods:
		from_date = report_start if accumulated else getdate(period.get("from_date"))

		value = frappe.db.sql(
			"""
			select sum(debit - credit)
			from `tabGL Entry`
			where is_cancelled = 0 and company = %(company)s and account in %(accounts)s
				and posting_date between %(from_date)s and %(to_date)s
			""",
			{
				"company": company,
				"accounts": accounts,
				"from_date": from_date,
				"to_date": getdate(period.get("to_date")),
			},
		)[0][0]

		values.append(flt(value))

	return values
