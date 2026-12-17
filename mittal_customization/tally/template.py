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


def build_templates():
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
		base = "".join(c if c.isalnum() or c == "_" else "_" for c in base)[:60]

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
	root_type = SIDE_ROOT_TYPE[side]
	reverse = 1 if side == "Liabilities" else 0
	block_codes = []

	for block, groups in get_groups(side):
		if block == PROFIT_AND_LOSS_BLOCK:
			continue

		block_code = builder.code(f"{prefix}_BLK", block)
		block_codes.append(block_code)

		builder.account_row(
			block_code,
			block,
			{"and": [["tally_block", "=", block], ["root_type", "=", root_type]]},
			indent=0,
			bold=1,
			reverse=reverse,
		)

		for group in groups:
			builder.account_row(
				builder.code(prefix, group.name),
				group.display_label or group.name,
				["tally_group", "=", group.name],
				indent=1,
				italic=1,
				reverse=reverse,
			)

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

	The chart of accounts is kept on perpetual inventory, so cost of goods sold is
	posted as it happens and there is no purchase ledger to read. With stock_display
	the trading account is still printed the way Tally prints it -- opening stock and
	purchases on the debit side, closing stock on the credit side below Direct Income.
	Purchases are derived from the inventory identity and the cost of goods sold group
	is left out of Direct Expenses, so the figure is not counted twice. Gross profit is
	unchanged either way and both columns add to the same total.
	"""
	builder = RowBuilder()
	plan = get_plan(builder, stock_display)

	trading = {side: [b["code"] for b in blocks if b["trading"]] for side, blocks in plan.items()}
	below = {side: [b["code"] for b in blocks if not b["trading"]] for side, blocks in plan.items()}

	if stock_display:
		# the stock lines are part of the trading account, not a note beside it
		trading["Expenses"] = [OPENING_STOCK_CODE, PURCHASES_CODE] + trading["Expenses"]
		trading["Income"] = trading["Income"] + [CLOSING_STOCK_CODE]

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
			stock_row(builder, PURCHASES_CODE, _("Purchase Accounts"), PURCHASES_API)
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


def get_plan(builder, stock_display=False):
	"""Reference codes for every block, worked out before any row is written so that a
	total on one side can refer to a block on the other."""
	plan = {}

	if stock_display:
		# reserved here so a block cannot take one of them
		builder.used_codes.update({OPENING_STOCK_CODE, PURCHASES_CODE, CLOSING_STOCK_CODE})

	for side in ("Expenses", "Income"):
		plan[side] = []

		for block, groups in get_groups(side):
			# the derived purchases line already carries the cost of goods sold, so the
			# group behind it is left out rather than counted a second time
			excluded = [
				group.name for group in groups if stock_display and group.name == COGS_GROUP
			]

			plan[side].append(
				{
					"block": block,
					"groups": [group for group in groups if group.name not in excluded],
					"excluded": excluded,
					"code": builder.code(f"{SIDE_PREFIX[side]}_BLK", block),
					"trading": block in TRADING_BLOCKS.get(side, ()),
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
	root_type = SIDE_ROOT_TYPE[side]
	reverse = 1 if side == "Income" else 0

	for entry in blocks:
		if entry["trading"] != trading_half:
			continue

		conditions = [["tally_block", "=", entry["block"]], ["root_type", "=", root_type]]
		for group in entry["excluded"]:
			conditions.append(["tally_group", "!=", group])

		builder.account_row(
			entry["code"],
			entry["block"],
			{"and": conditions},
			indent=0,
			bold=1,
			reverse=reverse,
			balance_type=PERIOD_MOVEMENT,
		)

		for group in entry["groups"]:
			builder.account_row(
				builder.code(SIDE_PREFIX[side], group.name),
				group.display_label or group.name,
				["tally_group", "=", group.name],
				indent=1,
				italic=1,
				reverse=reverse,
				balance_type=PERIOD_MOVEMENT,
			)

		builder.blank()


def total_of(codes):
	return " + ".join(codes) if codes else "0"
