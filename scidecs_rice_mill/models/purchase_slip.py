# -*- coding: utf-8 -*-
"""Purchase slip: what the seller is paid for one or more loads, and its settlement on a vendor bill."""
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .compat import AVERAGE, NO_TOTAL, PO_LINE_UOM, check_access
from .mill_config import BORNE_BY
from .mill_mixin import KG_PER_QUINTAL, WEIGHT_DIGITS


class RiceMillPurchase(models.Model):
    _name = "rice.mill.purchase"
    _description = "Grain Purchase Slip"
    _inherit = ["mail.thread", "mail.activity.mixin", "rice.mill.mixin"]
    _order = "date desc, id desc"
    _check_company_auto = True

    name = fields.Char("Slip No.", required=True, readonly=True, copy=False, default=lambda self: self.env._("New"))
    state = fields.Selection([
        ("draft", "Draft"), ("received", "In Stock"), ("billed", "Settled"), ("cancel", "Cancelled")], "Status",
        default="draft", required=True, tracking=True, copy=False, index=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id", store=True)
    date = fields.Date(required=True, default=fields.Date.context_today)
    partner_id = fields.Many2one("res.partner", "Farmer / Seller", required=True, tracking=True, check_company=True)
    agent_id = fields.Many2one("res.partner", "Agent", compute="_compute_agent", store=True, readonly=False,
                               domain=[("is_rice_mill_agent", "=", True)], check_company=True)
    pay_to = fields.Selection([("seller", "Farmer / seller"), ("agent", "Agent")], "Bill From", required=True,
                              default="seller", help="Whose name the vendor bill is in, and who is paid.")
    bill_partner_id = fields.Many2one("res.partner", "Payable To", compute="_compute_bill_partner", store=True)
    season_id = fields.Many2one("rice.mill.season", compute="_compute_season", store=True, readonly=False,
                                check_company=True)
    rate_uom_id = fields.Many2one(
        "uom.uom", "Rate per", required=True,
        default=lambda self: self.env.ref("scidecs_rice_mill.uom_quintal"),
        domain=lambda self: [("id", "in", self.env["rice.mill.mixin"]._weight_uoms().ids)])
    line_ids = fields.One2many("rice.mill.purchase.line", "slip_id", "Loads", copy=False)

    net_kg = fields.Float("Net Weight (kg)", digits=(16, 2), compute="_compute_totals", store=True)
    payable_kg = fields.Float("Payable Weight (kg)", digits=(16, 2), compute="_compute_totals", store=True)
    grain_value = fields.Monetary(compute="_compute_totals", store=True)
    other_deduction = fields.Monetary("Labour & Other Deductions", help="Unloading, freight or anything else held back.")
    other_note = fields.Char("Deduction Note")
    market_fee_percent = fields.Float("Market Fee %", digits=(16, 3), compute="_compute_charges_setup", store=True,
                                      readonly=False)
    market_fee_borne = fields.Selection(BORNE_BY, "Market Fee", compute="_compute_charges_setup", store=True,
                                        readonly=False)
    commission_type = fields.Selection([("percent", "% of payable value"), ("quintal", "Amount per quintal")],
                                       compute="_compute_charges_setup", store=True, readonly=False)
    commission_rate = fields.Float("Commission Rate", digits=(16, 3), compute="_compute_commission_rate", store=True,
                                   readonly=False)
    commission_borne = fields.Selection(BORNE_BY, "Commission", compute="_compute_charges_setup", store=True,
                                        readonly=False)
    market_fee = fields.Monetary("Market Fee Amount", compute="_compute_totals", store=True)
    commission = fields.Monetary("Commission Amount", compute="_compute_totals", store=True)
    amount_payable = fields.Monetary("Payable to Seller", compute="_compute_totals", store=True, tracking=True,
                                     help="Before any purchase tax set on the product.")
    mill_cost = fields.Monetary("Cost to the Mill", compute="_compute_totals", store=True,
                                help="Payable to the seller plus market fee and commission.")
    average_rate = fields.Monetary("Average Cost per Quintal", compute="_compute_totals", store=True, **NO_TOTAL)
    adjust_advances = fields.Boolean("Set Off Advances", default=True)
    advance_open = fields.Monetary("Open Advances", compute="_compute_advance")
    amount_to_pay = fields.Monetary("Left to Pay", compute="_compute_advance")
    below_reference = fields.Boolean(compute="_compute_below_reference")

    purchase_order_id = fields.Many2one("purchase.order", readonly=True, copy=False)
    bill_id = fields.Many2one("account.move", "Vendor Bill", readonly=True, copy=False)
    note = fields.Text()

    # --------------------------------------------------------------- computes
    @api.depends("partner_id")
    def _compute_agent(self):
        for slip in self:
            if slip.partner_id.rice_mill_agent_id and not slip.agent_id:
                slip.agent_id = slip.partner_id.rice_mill_agent_id

    @api.depends("pay_to", "partner_id", "agent_id")
    def _compute_bill_partner(self):
        for slip in self:
            slip.bill_partner_id = slip.agent_id if slip.pay_to == "agent" else slip.partner_id

    @api.depends("date", "company_id")
    def _compute_season(self):
        for slip in self:
            slip.season_id = self._default_season(slip.date, slip.company_id)

    @api.depends("season_id")
    def _compute_charges_setup(self):
        for slip in self:
            season = slip.season_id
            slip.market_fee_percent = season.market_fee_percent
            slip.market_fee_borne = season.market_fee_borne or "mill"
            slip.commission_type = season.commission_type or "percent"
            slip.commission_borne = season.commission_borne or "mill"

    @api.depends("season_id", "agent_id")
    def _compute_commission_rate(self):
        for slip in self:
            slip.commission_rate = slip.season_id.commission_rate if slip.agent_id else 0

    @api.depends("line_ids.net_kg", "line_ids.payable_kg", "line_ids.amount", "other_deduction", "market_fee_percent",
                 "market_fee_borne", "commission_type", "commission_rate", "commission_borne")
    def _compute_totals(self):
        for slip in self:
            currency = slip.currency_id or self.env.company.currency_id
            slip.net_kg = sum(slip.line_ids.mapped("net_kg"))
            slip.payable_kg = sum(slip.line_ids.mapped("payable_kg"))
            value = sum(slip.line_ids.mapped("amount"))
            fee = currency.round(value * slip.market_fee_percent / 100)
            if slip.commission_type == "quintal":
                commission = currency.round(slip.payable_kg / KG_PER_QUINTAL * slip.commission_rate)
            else:
                commission = currency.round(value * slip.commission_rate / 100)
            held_back = slip.other_deduction
            held_back += fee if slip.market_fee_borne == "farmer" else 0
            held_back += commission if slip.commission_borne == "farmer" else 0
            slip.grain_value = value
            slip.market_fee = fee
            slip.commission = commission
            slip.amount_payable = value - held_back
            slip.mill_cost = value - held_back + fee + commission
            slip.average_rate = slip.mill_cost / slip.net_kg * KG_PER_QUINTAL if slip.net_kg else 0

    def _advance_lines(self):
        """Posted advances of the payee that are not used up yet."""
        self.ensure_one()
        return self.env["account.move.line"].search([
            ("partner_id", "=", self.bill_partner_id.commercial_partner_id.id),
            ("company_id", "=", self.company_id.id), ("parent_state", "=", "posted"),
            ("account_id.account_type", "=", "liability_payable"), ("reconciled", "=", False),
            ("payment_id.is_rice_mill_advance", "=", True), ("amount_residual", ">", 0)], order="date, id")

    @api.depends("bill_partner_id", "company_id", "amount_payable", "adjust_advances", "state", "bill_id.amount_residual")
    def _compute_advance(self):
        for slip in self:
            if slip.bill_id:
                slip.advance_open = sum(slip._advance_lines().mapped("amount_residual"))
                slip.amount_to_pay = slip.bill_id.amount_residual
                continue
            slip.advance_open = (
                sum(slip._advance_lines().mapped("amount_residual")) if slip.bill_partner_id else 0)
            used = min(slip.advance_open, max(0, slip.amount_payable)) if slip.adjust_advances else 0
            slip.amount_to_pay = slip.amount_payable - used

    @api.depends("line_ids.below_reference")
    def _compute_below_reference(self):
        for slip in self:
            slip.below_reference = any(slip.line_ids.mapped("below_reference"))

    @api.constrains("pay_to", "agent_id")
    def _check_agent(self):
        for slip in self:
            if slip.pay_to == "agent" and not slip.agent_id:
                raise ValidationError(self.env._("Choose the agent who is paid."))

    @api.constrains("other_deduction", "market_fee_percent", "commission_rate", "commission_type")
    def _check_charges(self):
        for slip in self:
            if min(slip.other_deduction, slip.market_fee_percent, slip.commission_rate) < 0 or (
                    slip.market_fee_percent > 100
                    or slip.commission_type == "percent" and slip.commission_rate > 100):
                raise ValidationError(self.env._("Check the market fee, commission and deductions."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            company = vals.get("company_id") or self.env.company.id
            vals["name"] = self.env["ir.sequence"].with_company(company).next_by_code("rice.mill.purchase")
        return super().create(vals_list)

    EDITABLE = {"note", "adjust_advances", "state", "bill_id", "purchase_order_id"}

    def write(self, vals):
        if any(s.state != "draft" for s in self):
            fields_ = {f for f in vals if not f.startswith(("message_", "activity_"))} - self.EDITABLE
            if fields_:
                raise UserError(self.env._("A purchase slip can only be changed while it is a draft."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_if_draft(self):
        if any(s.state not in ("draft", "cancel") for s in self):
            raise UserError(self.env._("Only a draft or cancelled purchase slip can be deleted."))

    # ---------------------------------------------------------------- receive
    def action_receive(self):
        """Confirm: purchase order, receipt into the godown under the lot, and nothing billed yet."""
        for slip in self:
            if slip.state != "draft":
                raise UserError(self.env._("%s is already in stock.", slip.name))
            if not slip.line_ids:
                raise UserError(self.env._("Add at least one load."))
            for line in slip.line_ids:
                line._check_ready()
            if slip.amount_payable < 0:
                raise UserError(self.env._("The deductions are more than the value of the grain."))
            if slip.commission and not slip.agent_id:
                raise UserError(self.env._("Choose the agent who earns the commission, or set it to 0."))
            if slip.market_fee and not slip.season_id.market_partner_id:
                raise UserError(self.env._(
                    "Set the Market Committee on the season, so the market fee has someone to be paid to."))
            slip._create_purchase_order()
            slip._receive_stock()
            slip.state = "received"
            gates = slip.line_ids.gate_id
            if gates:
                gates._finish()
                gates.transfer_id = slip.purchase_order_id.picking_ids[:1]

    def _create_purchase_order(self):
        self.ensure_one()
        quintal = self._uom_quintal()
        order = self.env["purchase.order"].with_company(self.company_id).create({
            "partner_id": self.bill_partner_id.id, "company_id": self.company_id.id,
            "currency_id": self.currency_id.id, "origin": self.name, "partner_ref": self.name,
            "date_order": fields.Datetime.now(),
            "picking_type_id": self._warehouse(self.company_id, self.line_ids[:1].location_id).in_type_id.id,
            "order_line": [(0, 0, {
                "product_id": line.product_id.id, "product_qty": line.net_kg / KG_PER_QUINTAL,
                PO_LINE_UOM: quintal.id,
                # The mill stocks what it weighed. The seller is paid for less, so each quintal costs less.
                "price_unit": line.amount / (line.net_kg / KG_PER_QUINTAL),
                "name": line._description_text(), "date_planned": fields.Datetime.now(),
            }) for line in self.line_ids],
        })
        order.button_confirm()
        if order.state not in ("purchase", "done"):
            raise UserError(self.env._(
                "This purchase is above your approval limit in the Purchase app. Ask a purchase manager to confirm it."))
        for line, order_line in zip(self.line_ids, order.order_line):
            line.order_line_id = order_line
        self.purchase_order_id = order

    def _receive_stock(self):
        self.ensure_one()
        pickings = self.purchase_order_id.picking_ids
        for picking in pickings:
            for move in picking.move_ids:
                line = self.line_ids.filtered(lambda l: l.order_line_id == move.purchase_line_id)
                lot = self._get_lot(line.product_id, line.lot_name or self.name, self.company_id, line.variety_id,
                                    self.season_id)
                move.location_dest_id = line.location_id
                self._set_move_lines(
                    move, [(move.location_id, lot, None, line.net_kg)], line.location_id)
                line.lot_id = lot
            self._validate_picking(picking)

    # ----------------------------------------------------------------- settle
    def action_settle(self):
        """Post the seller's bill, put fee and commission on their payees' bills, set off advances."""
        check_access(self.env["account.move"], "write")
        for slip in self:
            if slip.state != "received":
                raise UserError(self.env._("Take the grain into stock before settling %s.", slip.name))
            if not self.env.user.has_group("account.group_account_invoice"):
                raise UserError(self.env._("Settling posts a vendor bill, which needs the Invoicing access right."))
            slip._create_bill()
            slip._add_charge_bills()
            slip.bill_id.action_post()
            slip.state = "billed"
            if slip.adjust_advances:
                slip._set_off_advances()

    def _charge_line(self, product_xmlid, label, amount):
        product = self.env.ref("scidecs_rice_mill." + product_xmlid).product_variant_id
        return {"product_id": product.id, "name": label, "quantity": 1, "price_unit": amount, "tax_ids": [(5, 0, 0)]}

    def _create_bill(self):
        self.ensure_one()
        order = self.purchase_order_id
        before = order.invoice_ids
        order.action_create_invoice()
        bill = order.invoice_ids - before
        if len(bill) != 1:
            raise UserError(self.env._("Odoo did not create a vendor bill for %s.", order.name))
        held_back = []
        if self.other_deduction:
            held_back.append(self._charge_line(
                "product_deduction", self.other_note or self.env._("Labour and other deductions"),
                -self.other_deduction))
        if self.market_fee and self.market_fee_borne == "farmer":
            held_back.append(self._charge_line(
                "product_market_fee", self.env._("Market fee %s%%", self.market_fee_percent), -self.market_fee))
        if self.commission and self.commission_borne == "farmer":
            held_back.append(self._charge_line("product_commission", self.env._("Agent commission"), -self.commission))
        rounding = self.currency_id.round(self.grain_value - bill.amount_untaxed)
        if rounding:
            held_back.append(self._charge_line("product_deduction", self.env._("Rounding"), rounding))
        bill.write({"invoice_date": self.date, "ref": self.name,
                    "invoice_line_ids": [(0, 0, line) for line in held_back]})
        self.bill_id = bill

    def _add_charge_bills(self):
        self.ensure_one()
        if self.market_fee:
            self._collect_charge(self.season_id.market_partner_id, "product_market_fee", self.env._(
                "Market fee %(percent)s%% on %(slip)s", percent=self.market_fee_percent, slip=self.name),
                self.market_fee)
        if self.commission:
            self._collect_charge(self.agent_id, "product_commission",
                                 self.env._("Commission on %s", self.name), self.commission)

    def _collect_charge(self, partner, product_xmlid, label, amount):
        """Fee and commission collect on one draft bill per payee until someone posts it."""
        if not partner:
            raise UserError(self.env._("Set the Market Committee on the season first."))
        line = [(0, 0, self._charge_line(product_xmlid, label, amount))]
        Move = self.env["account.move"].with_company(self.company_id)
        bill = Move.search([("move_type", "=", "in_invoice"), ("state", "=", "draft"),
                            ("partner_id", "=", partner.id), ("company_id", "=", self.company_id.id),
                            ("is_rice_mill_charges", "=", True)], limit=1)
        if bill:
            bill.write({"invoice_line_ids": line})
        else:
            Move.create({"move_type": "in_invoice", "partner_id": partner.id, "company_id": self.company_id.id,
                         "currency_id": self.currency_id.id, "is_rice_mill_charges": True, "invoice_line_ids": line})

    def _set_off_advances(self):
        self.ensure_one()
        advances = self._advance_lines()
        due = self.bill_id.line_ids.filtered(
            lambda l: l.account_id.account_type == "liability_payable" and not l.reconciled)
        for account in due.account_id:
            lines = advances.filtered(lambda l: l.account_id == account)
            if lines:
                (lines | due.filtered(lambda l: l.account_id == account)).reconcile()

    # ---------------------------------------------------------------- buttons
    def action_cancel(self):
        if any(s.state != "draft" for s in self):
            raise UserError(self.env._(
                "The grain is already in stock. Return it from the receipt and credit the bill in Odoo instead."))
        self.state = "cancel"

    def action_draft(self):
        for slip in self.filtered(lambda s: s.state == "cancel"):
            slip.state = "draft"
            slip.line_ids._check_gate()

    def action_view_order(self):
        return self._open(self.purchase_order_id, self.env._("Purchase Order"))

    def action_view_receipt(self):
        return self._open(self.purchase_order_id.picking_ids, self.env._("Receipt"))

    def action_view_bill(self):
        return self._open(self.bill_id, self.env._("Vendor Bill"))

    def action_new_advance(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("scidecs_rice_mill.action_advance")
        action.update(views=[(False, "form")], view_mode="form", context={
            "default_payment_type": "outbound", "default_partner_type": "supplier",
            "default_is_rice_mill_advance": True, "default_partner_id": self.bill_partner_id.id})
        return action


class RiceMillPurchaseLine(models.Model):
    _name = "rice.mill.purchase.line"
    _description = "Purchase Slip Load"
    _inherit = ["rice.mill.mixin"]
    _order = "slip_id desc, id"
    _check_company_auto = True

    slip_id = fields.Many2one("rice.mill.purchase", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="slip_id.company_id", store=True)
    currency_id = fields.Many2one(related="slip_id.currency_id")
    state = fields.Selection(string="Status", related="slip_id.state", store=True)
    date = fields.Date(related="slip_id.date", store=True)
    partner_id = fields.Many2one(related="slip_id.partner_id", store=True)
    agent_id = fields.Many2one(related="slip_id.agent_id", store=True)
    season_id = fields.Many2one(related="slip_id.season_id", store=True)
    gate_id = fields.Many2one("rice.mill.gate", "Gate Slip", check_company=True, index=True, ondelete="restrict",
                              domain="[('state', '=', 'accepted'), ('purpose', '=', 'purchase')]")
    product_id = fields.Many2one("product.product", "Grain", required=True, check_company=True,
                                 compute="_compute_from_gate", store=True, readonly=False, precompute=True,
                                 domain=[("rice_mill_type", "=", "grain")])
    variety_id = fields.Many2one("rice.mill.variety", compute="_compute_from_gate", store=True, readonly=False, precompute=True)
    location_id = fields.Many2one("stock.location", "Godown", compute="_compute_from_gate", store=True, readonly=False, precompute=True,
                                  domain="[('usage', '=', 'internal')]", check_company=True)
    lot_name = fields.Char("Lot", compute="_compute_from_gate", store=True, readonly=False, precompute=True)
    lot_id = fields.Many2one("stock.lot", "Stock Lot", readonly=True, copy=False)
    net_kg = fields.Float("Net (kg)", digits=(16, 2), compute="_compute_from_gate", store=True, readonly=False, precompute=True)
    deduction_kg = fields.Float("Weight Cut (kg)", digits=(16, 2), compute="_compute_from_gate", store=True,
                                readonly=False, precompute=True)
    payable_kg = fields.Float("Payable (kg)", digits=(16, 2), compute="_compute_amount", store=True)
    payable_qty = fields.Float("Payable Weight", digits=WEIGHT_DIGITS, compute="_compute_amount", store=True,
                               help="In the unit of the rate.", **NO_TOTAL)
    reference_rate = fields.Monetary("Reference", compute="_compute_reference", **NO_TOTAL)
    rate = fields.Monetary("Rate", compute="_compute_rate", store=True, readonly=False, **AVERAGE)
    rate_cut = fields.Monetary("Rate Cut", compute="_compute_rate_cut", store=True, readonly=False, **AVERAGE)
    amount = fields.Monetary(compute="_compute_amount", store=True)
    below_reference = fields.Boolean(compute="_compute_reference")
    order_line_id = fields.Many2one("purchase.order.line", readonly=True, copy=False)

    @api.depends("gate_id")
    def _compute_from_gate(self):
        for line in self:
            gate = line.gate_id
            if gate:
                line.product_id = gate.product_id
                line.variety_id = gate.variety_id
                line.location_id = gate.location_id
                line.lot_name = gate.name
                line.net_kg = gate.net_kg
                line.deduction_kg = gate.net_kg - gate.payable_kg
            else:
                line.product_id = line.product_id
                line.variety_id = line.variety_id
                line.lot_name = line.lot_name
                line.net_kg = line.net_kg
                line.deduction_kg = line.deduction_kg
                line.location_id = line.location_id or self.env["stock.warehouse"].search(
                    [("company_id", "=", (line.slip_id.company_id or self.env.company).id)], limit=1).lot_stock_id

    def _reference(self):
        """Reference price in the unit of the rate."""
        self.ensure_one()
        season, uom = self.slip_id.season_id, self.slip_id.rate_uom_id
        if not season or not self.product_id:
            return 0.0
        return season._reference_price(self.product_id, self.variety_id) * self._to_kg(1, uom) / KG_PER_QUINTAL

    @api.depends("product_id", "variety_id", "slip_id.season_id", "slip_id.rate_uom_id")
    def _compute_rate(self):
        for line in self:
            line.rate = line._reference() or line.rate

    @api.depends("product_id", "variety_id", "slip_id.season_id", "slip_id.rate_uom_id", "rate")
    def _compute_reference(self):
        for line in self:
            line.reference_rate = line._reference()
            line.below_reference = bool(line.reference_rate and line.currency_id.compare_amounts(
                line.rate, line.reference_rate) < 0)

    @api.depends("gate_id", "rate", "slip_id.rate_uom_id")
    def _compute_rate_cut(self):
        for line in self:
            gate = line.gate_id
            if not gate:
                line.rate_cut = line.rate_cut
                continue
            per_unit = gate.price_deduction_amount * self._to_kg(1, line.slip_id.rate_uom_id) / KG_PER_QUINTAL
            line.rate_cut = line.rate * gate.price_deduction_percent / 100 + per_unit

    @api.depends("net_kg", "deduction_kg", "rate", "rate_cut", "slip_id.rate_uom_id", "slip_id.currency_id")
    def _compute_amount(self):
        for line in self:
            currency = line.slip_id.currency_id or self.env.company.currency_id
            line.payable_kg = line.net_kg - line.deduction_kg
            line.payable_qty = self._from_kg(line.payable_kg, line.slip_id.rate_uom_id)
            unit_kg = self._to_kg(1, line.slip_id.rate_uom_id) or 1
            line.amount = currency.round(line.payable_kg / unit_kg * (line.rate - line.rate_cut))

    @api.constrains("gate_id", "slip_id")
    def _check_gate(self):
        for line in self.filtered("gate_id"):
            if line.slip_id.state == "cancel":
                continue
            if self.search_count([("gate_id", "=", line.gate_id.id), ("id", "!=", line.id),
                                  ("slip_id.state", "!=", "cancel")]):
                raise ValidationError(self.env._("%s is already on another purchase slip.", line.gate_id.name))
            if line.gate_id.partner_id != line.slip_id.partner_id:
                raise ValidationError(self.env._("%s belongs to another seller.", line.gate_id.name))

    @api.constrains("net_kg", "deduction_kg", "rate", "rate_cut")
    def _check_amounts(self):
        for line in self:
            if min(line.net_kg, line.deduction_kg, line.rate, line.rate_cut) < 0 or (
                    line.deduction_kg > line.net_kg or line.rate_cut > line.rate):
                raise ValidationError(self.env._("A weight or rate cut cannot be negative or more than the whole."))

    def write(self, vals):
        if any(line.slip_id.state != "draft" for line in self) and set(vals) - {"lot_id", "order_line_id"}:
            raise UserError(self.env._("A purchase slip can only be changed while it is a draft."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_if_draft(self):
        if any(line.slip_id.state not in ("draft", "cancel") for line in self):
            raise UserError(self.env._("A purchase slip can only be changed while it is a draft."))

    def _check_ready(self):
        self.ensure_one()
        self._check_weight_product(self.product_id)
        if self.gate_id and (self.gate_id.state != "accepted" or self.gate_id.net_kg != self.net_kg):
            raise UserError(self.env._(
                "%s must be accepted, and its net weight must match the slip.", self.gate_id.name))
        if self.payable_kg <= 0 or self.rate <= 0:
            raise UserError(self.env._("Enter the weight and the rate of every load."))
        if not self.location_id:
            raise UserError(self.env._("Choose the godown for every load."))

    def _description_text(self):
        self.ensure_one()
        text = self.env._(
            "%(product)s, lot %(lot)s: net %(net).0f kg, payable %(payable).0f kg at %(rate).2f per %(unit)s",
            product=self.product_id.display_name, lot=self.lot_name or self.slip_id.name, net=self.net_kg,
            payable=self.payable_kg, rate=self.rate - self.rate_cut, unit=self.slip_id.rate_uom_id.name)
        return text


class AccountMove(models.Model):
    _inherit = "account.move"

    is_rice_mill_charges = fields.Boolean("Collects Mill Charges", readonly=True, copy=False,
                                          help="Draft bill on which market fee or commission is being collected.")
