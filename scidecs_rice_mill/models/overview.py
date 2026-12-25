# -*- coding: utf-8 -*-
"""First screen: today at the mill, and the next step for each document that is waiting."""
from datetime import timedelta

from odoo import _
from odoo import api, fields, models

from .mill_mixin import WEIGHT_DIGITS


class RiceMillOverview(models.TransientModel):
    _name = "rice.mill.overview"
    _description = "Mill Overview"

    name = fields.Char(default=lambda self: _("Mill Overview"))
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    season_id = fields.Many2one("rice.mill.season", compute="_compute_numbers")
    is_set_up = fields.Boolean(compute="_compute_numbers")
    at_gate = fields.Integer("Vehicles at the Gate", compute="_compute_numbers")
    to_slip = fields.Integer("Loads Waiting for a Slip", compute="_compute_numbers")
    to_settle = fields.Integer("Slips to Settle", compute="_compute_numbers")
    milling = fields.Integer("Batches Being Milled", compute="_compute_numbers")
    received_today = fields.Float("Grain Received Today (qtl)", digits=WEIGHT_DIGITS, compute="_compute_numbers")
    dispatched_today = fields.Float("Dispatched Today (qtl)", digits=WEIGHT_DIGITS, compute="_compute_numbers")
    milled_week = fields.Float("Milled in 7 Days (qtl)", digits=WEIGHT_DIGITS, compute="_compute_numbers")
    yield_week = fields.Float("Main Yield in 7 Days %", digits=(16, 2), compute="_compute_numbers")
    low_yield = fields.Integer("Batches Below Target (7 Days)", compute="_compute_numbers")
    grain_stock = fields.Float("Own Grain in Stock (qtl)", digits=WEIGHT_DIGITS, compute="_compute_numbers")
    main_stock = fields.Float("Own Rice / Flour in Stock (qtl)", digits=WEIGHT_DIGITS, compute="_compute_numbers")
    customer_stock = fields.Float("Customers' Stock Held (qtl)", digits=WEIGHT_DIGITS, compute="_compute_numbers")
    farmer_balance = fields.Monetary("Owed to Farmers & Agents", compute="_compute_numbers")
    rice_due = fields.Float("CMR & Job Rice to Deliver (qtl)", digits=WEIGHT_DIGITS, compute="_compute_numbers")
    late_orders = fields.Integer("Late CMR & Job Orders", compute="_compute_numbers")

    @api.depends("company_id")
    def _compute_numbers(self):
        env = self.env
        for screen in self:
            company = [("company_id", "=", screen.company_id.id)]
            today = fields.Date.context_today(screen)
            start = env["rice.mill.daily.register"]._utc(today)
            Gate, Batch, Slip = env["rice.mill.gate"], env["rice.mill.batch"], env["rice.mill.purchase"]
            done = Gate.search(company + [("state", "=", "done"), ("date_done", ">=", start)])
            week = Batch.search(company + [("state", "=", "done"), ("date", ">", today - timedelta(days=7)),
                                           ("date", "<=", today)])
            stock = env["rice.mill.stock.report"].search(company)
            own = stock.filtered(lambda s: not s.owner_id)
            orders = env["rice.mill.contract"].search(company + [("state", "=", "open")])
            screen.season_id = env["rice.mill.mixin"]._default_season(today, screen.company_id)
            screen.is_set_up = bool(env["rice.mill.recipe"].search_count(company))
            screen.at_gate = Gate.search_count(company + [("state", "in", ("draft", "weighed"))])
            screen.to_slip = Gate.search_count(company + screen._to_slip_domain())
            screen.to_settle = Slip.search_count(company + [("state", "=", "received")])
            screen.milling = Batch.search_count(company + [("state", "=", "progress")])
            screen.received_today = sum(done.filtered(lambda g: g.direction == "in").mapped("net_kg")) / 100
            screen.dispatched_today = sum(done.filtered(lambda g: g.direction == "out").mapped("net_kg")) / 100
            grain = sum(week.mapped("input_qtl"))
            screen.milled_week = grain
            screen.yield_week = sum(week.mapped("main_qtl")) / grain * 100 if grain else 0
            screen.low_yield = len(week.filtered("low_yield"))
            screen.grain_stock = sum(own.filtered(lambda s: s.kind == "grain").mapped("quantity_qtl"))
            screen.main_stock = sum(own.filtered(lambda s: s.kind == "main").mapped("quantity_qtl"))
            screen.customer_stock = sum((stock - own).mapped("quantity_qtl"))
            screen.farmer_balance = sum(env["rice.mill.farmer.balance"].search(company).mapped("balance"))
            screen.rice_due = sum(max(0, order.balance_qtl) for order in orders)
            screen.late_orders = len(orders.filtered("is_late"))

    @api.model
    def _to_slip_domain(self):
        return [("state", "=", "accepted"), ("purpose", "=", "purchase"), ("slip_line_ids", "=", False)]

    @api.model
    def action_overview(self):
        screen = self.create({})
        return {"type": "ir.actions.act_window", "name": _("Overview"), "res_model": self._name,
                "res_id": screen.id, "view_mode": "form", "views": [(False, "form")], "target": "current"}

    def action_open(self):
        """Open the list named in the button's context, filtered to what the number counts."""
        week = fields.Date.context_today(self) - timedelta(days=7)
        lists = {
            "at_gate": ("action_gate", [("state", "in", ("draft", "weighed"))]),
            "to_slip": ("action_gate", self._to_slip_domain()),
            "to_settle": ("action_purchase_slip", [("state", "=", "received")]),
            "milling": ("action_batch", [("state", "=", "progress")]),
            "low_yield": ("action_batch", [("low_yield", "=", True), ("state", "=", "done"), ("date", ">", week)]),
            "milled": ("action_batch", [("state", "=", "done"), ("date", ">", week)]),
            "stock": ("action_stock_report", []),
            "farmers": ("action_farmer_balance", []),
            "late": ("action_contract_all", [("is_late", "=", True)]),
            "due": ("action_contract_all", [("state", "=", "open")]),
        }
        xmlid, domain = lists[self.env.context["mill_list"]]
        action = self.env["ir.actions.act_window"]._for_xml_id("scidecs_rice_mill." + xmlid)
        action.update(domain=domain + [("company_id", "=", self.company_id.id)], context={})
        return action
