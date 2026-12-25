# -*- coding: utf-8 -*-
"""Grain that belongs to someone else: job milling and custom milled rice (CMR)."""
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_round

from .mill_mixin import KG_PER_QUINTAL, WEIGHT_DIGITS


class RiceMillContract(models.Model):
    _name = "rice.mill.contract"
    _description = "Job Milling / CMR Order"
    _inherit = ["mail.thread", "mail.activity.mixin", "rice.mill.mixin"]
    _order = "date desc, id desc"
    _check_company_auto = True

    name = fields.Char("Order No.", required=True, readonly=True, copy=False, default=lambda self: self.env._("New"))
    type = fields.Selection([("job", "Job milling"), ("cmr", "Custom milled rice (CMR)")],
                            required=True, default="job", readonly=True)
    state = fields.Selection([("open", "Open"), ("closed", "Closed"), ("cancel", "Cancelled")], "Status",
                             default="open", required=True, tracking=True, copy=False)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    partner_id = fields.Many2one("res.partner", "Customer / Agency", required=True, tracking=True, check_company=True)
    reference = fields.Char("Their Order No.")
    date = fields.Date(required=True, default=fields.Date.context_today)
    date_due = fields.Date("Deliver By", tracking=True)
    season_id = fields.Many2one("rice.mill.season", check_company=True, default=lambda self: self.env[
        "rice.mill.mixin"]._default_season())
    product_id = fields.Many2one("product.product", "Grain", required=True, check_company=True,
                                 domain=[("rice_mill_type", "=", "grain")])
    variety_id = fields.Many2one("rice.mill.variety")
    process = fields.Selection([("raw", "Raw"), ("parboiled", "Parboiled")], default="raw", required=True)
    outturn_percent = fields.Float("Out-turn %", digits=(16, 3), compute="_compute_outturn", store=True,
                                   readonly=False, tracking=True,
                                   help="Rice due for every 100 kg of paddy received. Filled from the season.")
    byproducts_to = fields.Selection([("mill", "Stay with the mill"), ("customer", "Go to the customer")],
                                     "By-products", required=True, default="mill")
    charge_rate = fields.Monetary("Milling Charge per Quintal", help="Charged on the grain milled.")
    note = fields.Text()

    gate_ids = fields.One2many("rice.mill.gate", "contract_id", "Gate Slips")
    batch_ids = fields.One2many("rice.mill.batch", "contract_id", "Batches")
    received_qtl = fields.Float("Grain Received (qtl)", digits=WEIGHT_DIGITS, compute="_compute_balance", store=True)
    milled_qtl = fields.Float("Grain Milled (qtl)", digits=WEIGHT_DIGITS, compute="_compute_balance", store=True)
    grain_balance_qtl = fields.Float("Grain to Mill (qtl)", digits=WEIGHT_DIGITS, compute="_compute_balance",
                                     store=True)
    produced_qtl = fields.Float("Produced for Them (qtl)", digits=WEIGHT_DIGITS, compute="_compute_balance",
                                store=True)
    due_qtl = fields.Float("Rice Due (qtl)", digits=WEIGHT_DIGITS, compute="_compute_balance", store=True,
                           help="CMR: grain received x out-turn. Job milling: what the batches produced for the customer.")
    delivered_qtl = fields.Float("Delivered (qtl)", digits=WEIGHT_DIGITS, compute="_compute_balance", store=True)
    balance_qtl = fields.Float("Still to Deliver (qtl)", digits=WEIGHT_DIGITS, compute="_compute_balance", store=True)
    is_late = fields.Boolean(compute="_compute_is_late", search="_search_is_late")
    invoice_ids = fields.Many2many("account.move", compute="_compute_invoices", groups="account.group_account_invoice")
    invoice_count = fields.Integer(compute="_compute_invoices", groups="account.group_account_invoice")

    @api.depends("type", "process", "season_id")
    def _compute_outturn(self):
        for contract in self:
            season = contract.season_id
            if contract.type != "cmr":
                contract.outturn_percent = 0
            elif season:
                contract.outturn_percent = (
                    season.outturn_parboiled if contract.process == "parboiled" else season.outturn_raw)

    @api.depends("type", "outturn_percent", "gate_ids.state", "gate_ids.net_kg", "gate_ids.purpose",
                 "batch_ids.state", "batch_ids.input_kg", "batch_ids.output_ids.customer_kg")
    def _compute_balance(self):
        for contract in self:
            done = contract.gate_ids.filtered(lambda g: g.state == "done")
            received = sum(done.filtered(lambda g: g.purpose == "job_in").mapped("net_kg"))
            delivered = sum(done.filtered(lambda g: g.purpose == "job_out").mapped("net_kg"))
            batches = contract.batch_ids.filtered(lambda b: b.state == "done")
            milled = sum(batches.mapped("input_kg"))
            produced = sum(batches.output_ids.mapped("customer_kg"))
            due = received * contract.outturn_percent / 100 if contract.type == "cmr" else produced
            contract.received_qtl = received / KG_PER_QUINTAL
            contract.milled_qtl = milled / KG_PER_QUINTAL
            contract.grain_balance_qtl = (received - milled) / KG_PER_QUINTAL
            contract.produced_qtl = produced / KG_PER_QUINTAL
            contract.due_qtl = due / KG_PER_QUINTAL
            contract.delivered_qtl = delivered / KG_PER_QUINTAL
            contract.balance_qtl = (due - delivered) / KG_PER_QUINTAL

    @api.depends("state", "date_due", "balance_qtl", "grain_balance_qtl")
    def _compute_is_late(self):
        today = fields.Date.context_today(self)
        for contract in self:
            contract.is_late = bool(contract.state == "open" and contract.date_due and contract.date_due < today and (
                float_compare(contract.balance_qtl, 0, precision_digits=3) > 0
                or float_compare(contract.grain_balance_qtl, 0, precision_digits=3) > 0))

    def _search_is_late(self, operator, value):
        late = [("state", "=", "open"), ("date_due", "<", fields.Date.context_today(self)),
                "|", ("balance_qtl", ">", 0.0005), ("grain_balance_qtl", ">", 0.0005)]
        wanted = (True in value) if operator in ("in", "not in") else bool(value)
        if wanted == (operator in ("=", "in")):
            return late
        return [("id", "not in", self.search(late).ids)]

    @api.depends("batch_ids.invoice_id")
    def _compute_invoices(self):
        for contract in self:
            contract.invoice_ids = contract.batch_ids.invoice_id
            contract.invoice_count = len(contract.invoice_ids)

    @api.constrains("outturn_percent", "charge_rate")
    def _check_values(self):
        for contract in self:
            if not 0 <= contract.outturn_percent <= 100:
                raise ValidationError(self.env._("The out-turn must be between 0 and 100%."))
            if contract.charge_rate < 0:
                raise ValidationError(self.env._("The milling charge cannot be negative."))

    @api.constrains("product_id")
    def _check_product(self):
        for contract in self:
            self._check_weight_product(contract.product_id)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            kind = vals.get("type") or self.env.context.get("default_type") or "job"
            company = vals.get("company_id") or self.env.company.id
            vals["name"] = self.env["ir.sequence"].with_company(company).next_by_code("rice.mill.contract." + kind)
        return super().create(vals_list)

    def write(self, vals):
        locked = {"partner_id", "company_id", "product_id", "type"} & set(vals)
        if locked and any(c.gate_ids.filtered(lambda g: g.state == "done") or c.batch_ids for c in self):
            for contract in self:
                for field in locked:
                    current = contract[field].id if field != "type" else contract.type
                    if current != vals[field]:
                        raise UserError(self.env._(
                            "Grain has already moved on %s. The customer, company and grain can no longer change.",
                            contract.name))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_used(self):
        if any(c.gate_ids or c.batch_ids for c in self):
            raise UserError(self.env._("An order with gate slips or batches cannot be deleted. Close it instead."))

    def _customer_share_kg(self, input_kg):
        """CMR rice still to be set aside for the agency once ``input_kg`` more has been milled."""
        self.ensure_one()
        milled = self.milled_qtl * KG_PER_QUINTAL + input_kg
        share = milled * self.outturn_percent / 100 - self.produced_qtl * KG_PER_QUINTAL
        return max(0.0, float_round(share, precision_digits=2))

    # ---------------------------------------------------------------- actions
    def action_close(self):
        for contract in self:
            open_kg = max(abs(contract.grain_balance_qtl), abs(contract.balance_qtl))
            if float_compare(open_kg, 0, precision_digits=3) > 0 and not self.env.user.has_group(
                    "scidecs_rice_mill.group_mill_manager"):
                raise UserError(self.env._(
                    "%s still has grain to mill or rice to deliver. Only a mill manager can close it like this.",
                    contract.name))
            contract.state = "closed"

    def action_reopen(self):
        self.state = "open"

    def action_cancel(self):
        if any(c.received_qtl or c.batch_ids.filtered(lambda b: b.state != "cancel") for c in self):
            raise UserError(self.env._("Grain has already moved on this order. Close it instead."))
        self.state = "cancel"

    def _new_document(self, model, name, **defaults):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": name, "res_model": model, "view_mode": "form",
                "views": [(False, "form")], "context": {"default_%s" % k: v for k, v in defaults.items()}}

    def action_receive(self):
        return self._new_document("rice.mill.gate", self.env._("Receive Grain"), purpose="job_in",
                                  contract_id=self.id, partner_id=self.partner_id.id, product_id=self.product_id.id,
                                  variety_id=self.variety_id.id)

    def action_deliver(self):
        return self._new_document("rice.mill.gate", self.env._("Deliver Rice"), purpose="job_out",
                                  contract_id=self.id, partner_id=self.partner_id.id, variety_id=self.variety_id.id)

    def action_mill(self):
        return self._new_document("rice.mill.batch", self.env._("Milling Batch"), contract_id=self.id,
                                  variety_id=self.variety_id.id)

    def action_view_gates(self):
        return self._open(self.gate_ids, self.env._("Gate Slips"))

    def action_view_batches(self):
        return self._open(self.batch_ids, self.env._("Batches"))

    def action_view_invoices(self):
        return self._open(self.invoice_ids, self.env._("Invoices"))

    def action_invoice(self):
        """Draft customer invoice for every finished batch that has none yet."""
        self.ensure_one()
        batches = self.batch_ids.filtered(
            lambda b: b.state == "done" and (not b.invoice_id or b.invoice_id.state == "cancel"))
        if not batches:
            raise UserError(self.env._("Every finished batch has already been invoiced."))
        if not self.charge_rate:
            raise UserError(self.env._("Enter the milling charge per quintal first."))
        product = self.env.ref("scidecs_rice_mill.product_milling_charge").product_variant_id
        invoice = self.env["account.move"].with_company(self.company_id).create({
            "move_type": "out_invoice", "partner_id": self.partner_id.id, "company_id": self.company_id.id,
            "invoice_origin": self.name, "ref": self.reference,
            "invoice_line_ids": [(0, 0, {
                "product_id": product.id, "quantity": batch.input_kg / KG_PER_QUINTAL,
                "price_unit": self.charge_rate,
                "name": self.env._("Milling charge, batch %(batch)s: %(qty).2f quintal", batch=batch.name,
                                   qty=batch.input_kg / KG_PER_QUINTAL),
            }) for batch in batches],
        })
        batches.invoice_id = invoice
        return self._open(invoice, self.env._("Milling Invoice"))
