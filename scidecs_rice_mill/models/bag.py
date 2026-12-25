# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .compat import sql_constraints


class RiceMillBagType(models.Model):
    _name = "rice.mill.bag.type"
    _description = "Gunny Bag Type"
    _order = "name"

    name = fields.Char(required=True)
    empty_weight = fields.Float("Empty Weight (kg)", digits=(16, 3),
                                help="Taken off the weighbridge weight for every bag on the vehicle.")
    active = fields.Boolean(default=True)

    sql_constraints(locals(), ("weight_positive", "CHECK(empty_weight >= 0)", "The bag weight cannot be negative."))


class RiceMillBagMove(models.Model):
    _name = "rice.mill.bag.move"
    _description = "Gunny Bag Entry"
    _order = "date desc, id desc"
    _rec_name = "bag_type_id"

    date = fields.Date(required=True, default=fields.Date.context_today)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    bag_type_id = fields.Many2one("rice.mill.bag.type", required=True, ondelete="restrict")
    partner_id = fields.Many2one("res.partner", "Party", index=True)
    reason = fields.Selection([
        ("grain_in", "Came with grain"),
        ("dispatch", "Left with a dispatch"),
        ("purchase", "Bought"),
        ("received", "Empty bags received"),
        ("issued", "Empty bags given out"),
        ("damaged", "Damaged or written off"),
        ("opening", "Opening count"),
    ], required=True, default="received")
    count = fields.Integer("Bags", required=True)
    quantity = fields.Integer("In / Out", compute="_compute_quantity", store=True,
                              help="Positive when bags came in, negative when they left.")
    gate_id = fields.Many2one("rice.mill.gate", "Gate Slip", readonly=True, ondelete="restrict", index=True)
    note = fields.Char()

    sql_constraints(locals(), ("count_positive", "CHECK(count > 0)", "Enter how many bags moved."))

    @api.depends("reason", "count")
    def _compute_quantity(self):
        for move in self:
            move.quantity = -move.count if move.reason in ("dispatch", "issued", "damaged") else move.count

    @api.constrains("reason", "gate_id")
    def _check_reason(self):
        for move in self:
            if move.reason in ("grain_in", "dispatch") and not move.gate_id:
                raise ValidationError(self.env._("Bags that came or left with grain are entered on the gate slip."))

    def write(self, vals):
        if any(move.gate_id for move in self) and set(vals) - {"note"}:
            raise UserError(self.env._("This entry belongs to a gate slip and cannot be changed here."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_gate(self):
        if any(move.gate_id for move in self):
            raise UserError(self.env._("This entry belongs to a gate slip and cannot be deleted."))
