# Copyright (c) 2026, SAW India and contributors
# For license information, please see license.txt

"""Builds the Tally format Financial Report Templates from the Tally Account Groups.

The templates are ordinary Financial Report Template records once written, so they can
be edited in the desk afterwards. Rebuild them after the chart of accounts changes:

	bench execute mittal_customization.tally.template.build_templates
"""

import frappe
from frappe import _

from mittal_customization.tally.config import BLOCK_ORDER, COGS_GROUP, TRADING_BLOCKS

BALANCE_SHEET_TEMPLATE = "Tally Balance Sheet"
PROFIT_AND_LOSS_TEMPLATE = "Tally Profit & Loss"

# Variants asked for during the reporting review. They are generated here with the rest
# so that a chart of accounts change cannot leave them behind.
STOCK_DISPLAY_TEMPLATE = "Tally Profit & Loss (Stock Display)"
STOCK_FIX_BALANCE_SHEET_TEMPLATE = "Tally Balance Sheet (Stock Fix)"

OPENING_STOCK_API = "ifrs_reporting.stock_balance_rows.get_opening_stock_values"
CLOSING_STOCK_API = "ifrs_reporting.stock_balance_rows.get_closing_stock_values"
PURCHASES_API = "mittal_customization.tally.stock_rows.get_purchase_values"

OPENING_STOCK_CODE = "E_OPENING_STOCK"
PURCHASES_CODE = "E_PURCHASE_ACCOUNTS"
CLOSING_STOCK_CODE = "I_CLOSING_STOCK"

CLOSING_BALANCE = "Closing Balance"
# the profit and loss account reports what moved during the period, not a running balance
PERIOD_MOVEMENT = "Period Movement (Debits - Credits)"

SIDE_ROOT_TYPE = {
	"Liabilities": "Liability",
	"Assets": "Asset",
	"Expenses": "Expense",
	"Income": "Income",
}
SIDE_PREFIX = {"Liabilities": "L", "Assets": "A", "Expenses": "E", "Income": "I"}

PROFIT_AND_LOSS_BLOCK = "Profit & Loss A/c"


def build_templates(commit=True):
	names = [
		BALANCE_SHEET_TEMPLATE,
		STOCK_FIX_BALANCE_SHEET_TEMPLATE,
		PROFIT_AND_LOSS_TEMPLATE,
		STOCK_DISPLAY_TEMPLATE,
	]

	build_balance_sheet_template(BALANCE_SHEET_TEMPLATE)
	build_balance_sheet_template(STOCK_FIX_BALANCE_SHEET_TEMPLATE)
	build_profit_and_loss_template(PROFIT_AND_LOSS_TEMPLATE)
	build_profit_and_loss_template(STOCK_DISPLAY_TEMPLATE, stock_display=True)

	# not while a document is mid-save: that would commit the caller's transaction too
	if commit:
		frappe.db.commit()

	return {"templates": names}


def get_groups(side):
	groups = frappe.get_all(
		"Tally Account Group",
		filters={"side": side},
		fields=["name", "display_label", "block", "display_order"],
		order_by="display_order asc",
	)

	blocks = {}
	for group in groups:
		blocks.setdefault(group.block, []).append(group)

	order = BLOCK_ORDER.get(side) or []

	def block_key(block):
		return (order.index(block) if block in order else len(order), block)

	return [(block, blocks[block]) for block in sorted(blocks, key=block_key)]


class RowBuilder:
	def __init__(self):
		self.rows = []
		self.used_codes = set()

	def code(self, prefix, name):
		base = f"{prefix}_{frappe.scrub(name)}".upper()
		# ascii only: a reference code is matched against [A-Za-z0-9_-], and a ledger
		# name carrying a letter such as N-tilde passes isalnum() but fails that
		base = "".join(c if (c.isascii() and c.isalnum()) or c == "_" else "_" for c in base)[:60]

		code = base
		suffix = 2
		while code in self.used_codes:
			code = f"{base}_{suffix}"
			suffix += 1

		self.used_codes.add(code)

		return code

	def add(self, data_source, **kwargs):
		row = {"data_source": data_source}
		row.update(kwargs)
		self.rows.append(row)

		return row

	def account_row(
		self, code, label, formula, indent=0, bold=0, italic=0, reverse=0, balance_type=CLOSING_BALANCE
	):
		return self.add(
			"Account Data",
			reference_code=code,
			display_name=label,
			indentation_level=indent,
			balance_type=balance_type,
			calculation_formula=frappe.as_json(formula),
			fieldtype="Currency",
			bold_text=bold,
			italic_text=italic,
			reverse_sign=reverse,
			hide_when_empty=1,
		)

	def blank(self):
		return self.add("Blank Line")


def build_balance_sheet_template(name=BALANCE_SHEET_TEMPLATE):
	builder = RowBuilder()
	totals = {}

	builder.add("Section Break")

	for side in ("Liabilities", "Assets"):
		builder.add("Column Break", display_name=side)
		totals[side] = build_side(builder, side)

	builder.add("Section Break")

	for side in ("Liabilities", "Assets"):
		if side == "Assets":
			builder.add("Column Break")

		builder.blank()
		builder.add(
			"Calculated Amount",
			reference_code=f"{SIDE_PREFIX[side]}_TOTAL",
			display_name="Total",
			indentation_level=0,
			calculation_formula=" + ".join(totals[side]) or "0",
			fieldtype="Currency",
			bold_text=1,
		)

	save_template(name, "Balance Sheet", builder.rows)


def build_side(builder, side):
	"""Emit one panel and return the reference codes that make up its total."""
	prefix = SIDE_PREFIX[side]
	reverse = 1 if side == "Liabilities" else 0
	block_codes = []
	blocks, children = get_account_tree(side)
	order = BLOCK_ORDER.get(side) or []

	def rank(account, order=order):
		name = account.account_name
		return (order.index(name) if name in order else len(order), name)

	for account in sorted(blocks, key=rank):
		if account.account_name == PROFIT_AND_LOSS_BLOCK:
			continue

		block_code = builder.code(f"{prefix}_BLK", account.account_name)
		block_codes.append(block_code)

		builder.account_row(
			block_code,
			account.account_name,
			subtree_filter(account),
			indent=0,
			bold=1,
			reverse=reverse,
		)

		for child in children.get(account.name, []):
			emit_subtree(builder, child, children, side, 1, reverse, set())

		builder.blank()

	if side == "Liabilities":
		block_codes.append(build_profit_and_loss_block(builder))

	return block_codes


def build_profit_and_loss_block(builder):
	"""Tally shows the brought forward balance and the current period side by side."""
	builder.account_row(
		"L_BLK_PROFIT_AND_LOSS",
		PROFIT_AND_LOSS_BLOCK,
		{
			"or": [
				["tally_block", "=", PROFIT_AND_LOSS_BLOCK],
				["root_type", "in", ["Income", "Expense"]],
			]
		},
		indent=0,
		bold=1,
		reverse=1,
	)

	builder.account_row(
		"L_PL_OPENING",
		"Opening Balance",
		["tally_block", "=", PROFIT_AND_LOSS_BLOCK],
		indent=1,
		italic=1,
		reverse=1,
	)

	builder.account_row(
		"L_PL_CURRENT",
		"Current Period",
		["root_type", "in", ["Income", "Expense"]],
		indent=1,
		italic=1,
		reverse=1,
	)

	builder.blank()

	return "L_BLK_PROFIT_AND_LOSS"


def save_template(name, report_type, rows):
	if frappe.db.exists("Financial Report Template", name):
		template = frappe.get_doc("Financial Report Template", name)
		template.rows = []
	else:
		template = frappe.new_doc("Financial Report Template")
		template.template_name = name

	template.report_type = report_type
	template.module = "Mittal Customization"
	template.disabled = 0

	for row in rows:
		template.append("rows", row)

	template.save(ignore_permissions=True)

	return template


def build_profit_and_loss_template(name=PROFIT_AND_LOSS_TEMPLATE, stock_display=False):
	"""The Tally profit and loss account: a trading half that closes at Gross Profit,
	and a second half below it that closes at Nett Profit.

	With stock_display the same statement also carries Opening Stock on the debit side
	and Closing Stock on the credit side, below Direct Income.

	Those two are notes beside the account, not part of it. The chart of accounts is on
	perpetual inventory, so the cost of goods sold is already posted against each sale
	and sits inside Direct Expenses; adding opening and closing stock to the arithmetic
	as well would count the same stock twice. They are therefore left out of the totals
	and out of gross and nett profit, which keeps every line of this statement equal to
	the same line of the standard report -- which is how the two are read side by side.
	"""
	builder = RowBuilder()
	plan = get_plan(builder, stock_display)

	trading = {side: [b["code"] for b in blocks if b["trading"]] for side, blocks in plan.items()}
	below = {side: [b["code"] for b in blocks if not b["trading"]] for side, blocks in plan.items()}

	# a row is stored under its reference code with its sign already reversed, so both
	# sides read as positive here and the formulas are plain arithmetic
	gross_profit = "({0}) - ({1})".format(total_of(trading["Income"]), total_of(trading["Expenses"]))
	nett_profit = "E_GROSS_PROFIT + ({0}) - ({1})".format(
		total_of(below["Income"]), total_of(below["Expenses"])
	)

	builder.add("Section Break")

	for side in ("Expenses", "Income"):
		builder.add("Column Break", display_name=_("Particulars"))

		if stock_display and side == "Expenses":
			stock_row(builder, OPENING_STOCK_CODE, _("Opening Stock"), OPENING_STOCK_API)
			builder.blank()

		emit_blocks(builder, plan[side], side, trading_half=True, stock_display=stock_display)

		if stock_display and side == "Income":
			stock_row(builder, CLOSING_STOCK_CODE, _("Closing Stock"), CLOSING_STOCK_API)
			builder.blank()

		if side == "Expenses":
			builder.add(
				"Calculated Amount",
				reference_code="E_GROSS_PROFIT",
				display_name=_("Gross Profit c/o"),
				indentation_level=0,
				calculation_formula=gross_profit,
				fieldtype="Currency",
				bold_text=1,
				italic_text=1,
			)
			subtotal = f"{total_of(trading['Expenses'])} + E_GROSS_PROFIT"
		else:
			subtotal = total_of(trading["Income"])

		builder.blank()

		# The stock display statement carries opening and closing stock as notes, so a
		# subtotal that leaves them out sits under a column whose printed lines add to
		# more than it does, and reads as a mistake. The standard report has no such
		# line either, and this statement is read against it.
		if not stock_display:
			builder.add(
				"Calculated Amount",
				reference_code=f"{SIDE_PREFIX[side]}_TRADING_TOTAL",
				display_name="",
				indentation_level=0,
				calculation_formula=subtotal,
				fieldtype="Currency",
			)

	builder.add("Section Break")

	for side in ("Expenses", "Income"):
		builder.add("Column Break", display_name=_("Particulars"))

		if side == "Income":
			builder.add(
				"Calculated Amount",
				reference_code="I_GROSS_PROFIT",
				display_name=_("Gross Profit b/f"),
				indentation_level=0,
				calculation_formula="E_GROSS_PROFIT",
				fieldtype="Currency",
				bold_text=1,
				italic_text=1,
			)
			builder.blank()

		emit_blocks(builder, plan[side], side, trading_half=False)

		if side == "Expenses":
			builder.add(
				"Calculated Amount",
				reference_code="E_NETT_PROFIT",
				display_name=_("Nett Profit"),
				indentation_level=0,
				calculation_formula=nett_profit,
				fieldtype="Currency",
				bold_text=1,
				italic_text=1,
			)
			total = f"{total_of(below['Expenses'])} + E_NETT_PROFIT"
		else:
			total = f"E_GROSS_PROFIT + ({total_of(below['Income'])})"

		builder.blank()
		builder.add(
			"Calculated Amount",
			reference_code=f"{SIDE_PREFIX[side]}_TOTAL",
			display_name=_("Total"),
			indentation_level=0,
			calculation_formula=total,
			fieldtype="Currency",
			bold_text=1,
		)

	save_template(name, "Profit and Loss Statement", builder.rows)


def get_account_tree(side):
	"""The real chart of accounts for one side, as the standard reports show it.

	The statements print this tree rather than a grouping of their own, so that a line
	on the Tally format and the same line on the standard report carry the same figure
	and open to the same thing when the two are read side by side.
	"""
	root_type = SIDE_ROOT_TYPE[side]
	accounts = frappe.get_all(
		"Account",
		filters={"root_type": root_type},
		fields=["name", "account_name", "parent_account", "is_group", "lft", "rgt"],
		order_by="lft asc",
	)

	names = {a.name for a in accounts}
	children = {}
	roots = []

	for account in accounts:
		if account.parent_account in names:
			children.setdefault(account.parent_account, []).append(account)
		else:
			roots.append(account)

	# the blocks are what sits directly under the root, as Tally prints them
	blocks = []
	for root in roots:
		blocks.extend(children.get(root.name, []))

	return blocks, children


def subtree_filter(account):
	"""A group stands for everything beneath it; a ledger stands for itself.

	Both are addressed by the nested set bounds rather than by name, because the filter
	is only allowed to name a field of the Account form and "name" is not one.
	"""
	if account.is_group:
		return {"and": [["lft", ">", account.lft], ["rgt", "<", account.rgt]]}

	return {"and": [["lft", ">=", account.lft], ["rgt", "<=", account.rgt]]}


def emit_subtree(builder, account, children, side, depth, reverse, skip):
	"""Print a node and everything under it, at the indentation of the real tree."""
	if account.name in skip:
		return

	builder.account_row(
		builder.code(SIDE_PREFIX[side], account.account_name),
		account.account_name,
		subtree_filter(account),
		indent=depth,
		italic=1,
		reverse=reverse,
		balance_type=PERIOD_MOVEMENT if side in ("Expenses", "Income") else CLOSING_BALANCE,
	)

	for child in children.get(account.name, []):
		emit_subtree(builder, child, children, side, depth + 1, reverse, skip)


def get_plan(builder, stock_display=False):
	"""Reference codes for every block, worked out before any row is written so that a
	total on one side can refer to a block on the other."""
	plan = {}

	if stock_display:
		# reserved here so a block cannot take one of them
		builder.used_codes.update({OPENING_STOCK_CODE, PURCHASES_CODE, CLOSING_STOCK_CODE})

	for side in ("Expenses", "Income"):
		plan[side] = []
		blocks, children = get_account_tree(side)
		order = BLOCK_ORDER.get(side) or []

		def rank(account, order=order):
			name = account.account_name
			return (order.index(name) if name in order else len(order), name)

		for account in sorted(blocks, key=rank):
			# the derived purchases line already carries the cost of goods sold, so the
			# ledgers behind it are left out rather than counted a second time
			# nothing is held back: every line of this statement has to equal the
			# same line of the standard report
			skip = set()

			plan[side].append(
				{
					"block": account.account_name,
					"account": account,
					"children": children,
					"skip": skip,
					"code": builder.code(f"{SIDE_PREFIX[side]}_BLK", account.account_name),
					"trading": account.account_name in TRADING_BLOCKS.get(side, ()),
				}
			)

	return plan


def stock_row(builder, code, label, api_path):
	"""A trading account line read from the stock ledger instead of the general ledger.

	Tally prints these even when they are nil, so they are not hidden when empty.
	"""
	builder.used_codes.add(code)

	return builder.add(
		"Custom API",
		reference_code=code,
		display_name=label,
		indentation_level=0,
		calculation_formula=api_path,
		fieldtype="Currency",
		bold_text=1,
		hide_when_empty=0,
	)


def emit_blocks(builder, blocks, side, trading_half, stock_display=False):
	reverse = 1 if side == "Income" else 0

	for entry in blocks:
		if entry["trading"] != trading_half:
			continue

		account = entry["account"]
		conditions = [["lft", ">", account.lft], ["rgt", "<", account.rgt]]
		if entry["skip"]:
			conditions.append(["tally_group", "!=", COGS_GROUP])

		builder.account_row(
			entry["code"],
			entry["block"],
			{"and": conditions},
			indent=0,
			bold=1,
			reverse=reverse,
			balance_type=PERIOD_MOVEMENT,
		)

		for child in entry["children"].get(account.name, []):
			emit_subtree(builder, child, entry["children"], side, 1, reverse, entry["skip"])

		builder.blank()


def total_of(codes):
	return " + ".join(codes) if codes else "0"
