# -*- coding: utf-8 -*-
"""Varieties, seasons with their rates, quality parameters, and company settings."""
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .compat import sql_constraints

BORNE_BY = [("mill", "Paid by the mill, on top"), ("farmer", "Deducted from the seller")]


class RiceMillVariety(models.Model):
    _name = "rice.mill.variety"
    _description = "Grain Variety"
    _order = "name"

    name = fields.Char(required=True)
    code = fields.Char()
    active = fields.Boolean(default=True)
    note = fields.Text()

    sql_constraints(locals(), ("name_uniq", "unique(name)", "This variety already exists."))


class RiceMillSeason(models.Model):
    _name = "rice.mill.season"
    _description = "Mill Season & Rates"
    _order = "date_start desc, id desc"

    name = fields.Char(required=True, help="For example Kharif 2026-27")
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    date_start = fields.Date(required=True)
    date_end = fields.Date(required=True)
    active = fields.Boolean(default=True)
    market_fee_percent = fields.Float("Market Fee %", digits=(16, 3), help="Mandi fee and cess on the payable value.")
    market_fee_borne = fields.Selection(BORNE_BY, "Market Fee Borne By", required=True, default="mill")
    market_partner_id = fields.Many2one("res.partner", "Market Committee", help="Who the market fee is paid to.")
    commission_type = fields.Selection([("percent", "% of payable value"), ("quintal", "Amount per quintal")],
                                       required=True, default="percent")
    commission_rate = fields.Float("Agent Commission", digits=(16, 3))
    commission_borne = fields.Selection(BORNE_BY, "Commission Borne By", required=True, default="mill")
    outturn_raw = fields.Float("CMR Out-turn % (raw)", digits=(16, 3),
                               help="Rice due for every 100 kg of paddy received, for raw rice.")
    outturn_parboiled = fields.Float("CMR Out-turn % (parboiled)", digits=(16, 3))
    rate_ids = fields.One2many("rice.mill.season.rate", "season_id", "Reference Prices", copy=True)
    note = fields.Text()

    @api.constrains("date_start", "date_end", "company_id", "active")
    def _check_dates(self):
        for season in self:
            if season.date_end < season.date_start:
                raise ValidationError(self.env._("The season must end after it starts."))
            if season.active and self.search_count([
                    ("id", "!=", season.id), ("company_id", "=", season.company_id.id),
                    ("date_start", "<=", season.date_end), ("date_end", ">=", season.date_start)]):
                raise ValidationError(self.env._("Another season already covers some of these dates."))

    @api.constrains("market_fee_percent", "commission_rate", "commission_type", "outturn_raw", "outturn_parboiled")
    def _check_rates(self):
        for season in self:
            percents = [season.market_fee_percent, season.outturn_raw, season.outturn_parboiled]
            if season.commission_type == "percent":
                percents.append(season.commission_rate)
            if any(p < 0 or p > 100 for p in percents) or season.commission_rate < 0:
                raise ValidationError(self.env._("Percentages must be between 0 and 100."))

    def _reference_price(self, product, variety):
        """Reference price per quintal: the line for this variety first, then the one for any variety."""
        self.ensure_one()
        lines = self.rate_ids.filtered(lambda r: r.product_id == product)
        line = lines.filtered(lambda r: variety and r.variety_id == variety) or lines.filtered(
            lambda r: not r.variety_id)
        return line[:1].price


class RiceMillSeasonRate(models.Model):
    _name = "rice.mill.season.rate"
    _description = "Reference Price"

    season_id = fields.Many2one("rice.mill.season", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="season_id.company_id", store=True)
    currency_id = fields.Many2one(related="season_id.currency_id")
    product_id = fields.Many2one("product.product", "Grain", required=True,
                                 domain=[("rice_mill_type", "=", "grain")])
    variety_id = fields.Many2one("rice.mill.variety", help="Leave empty for every variety.")
    price = fields.Monetary("Price per Quintal", required=True,
                            help="For example the minimum support price you must not buy below.")


class RiceMillQualityParameter(models.Model):
    _name = "rice.mill.quality.parameter"
    _description = "Grain Quality Parameter"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    unit = fields.Char(default="%")
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", help="Leave empty to use it in every company.")
    product_ids = fields.Many2many("product.product", string="Only for Grain",
                                   domain=[("rice_mill_type", "=", "grain")],
                                   help="Leave empty to check it on every grain.")
    direction = fields.Selection([("max", "Deduct above the limit"), ("min", "Deduct below the limit")],
                                 required=True, default="max")
    limit = fields.Float("Allowed Limit", digits=(16, 2))
    method = fields.Selection([
        ("none", "Record only"),
        ("weight", "% of weight"),
        ("price_percent", "% of price"),
        ("price_amount", "Amount per quintal"),
    ], "Deduct", required=True, default="none")
    factor = fields.Float("Deduction per Point", digits=(16, 3), default=1.0,
                          help="Deducted for each full or part point beyond the limit. With 1 and % of weight, "
                               "2 points over the limit cost 2% of the weight.")
    reject_limit = fields.Float("Reject Beyond", digits=(16, 2),
                                help="Beyond this value only a mill manager can accept the load. 0 means no such limit.")

    @api.constrains("factor", "limit", "reject_limit")
    def _check_values(self):
        for parameter in self:
            if min(parameter.factor, parameter.limit, parameter.reject_limit) < 0:
                raise ValidationError(self.env._("Limits and deductions cannot be negative."))


class ResCompany(models.Model):
    _inherit = "res.company"

    rice_mill_gate_uom_id = fields.Many2one("uom.uom", "Weighbridge Unit")
    rice_mill_batch_uom_id = fields.Many2one("uom.uom", "Milling Unit")
    rice_mill_loss_limit = fields.Float("Milling Loss Alert %", digits=(16, 2))


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    rice_mill_gate_uom_id = fields.Many2one(
        related="company_id.rice_mill_gate_uom_id", readonly=False,
        domain=lambda self: [("id", "in", self.env["rice.mill.mixin"]._weight_uoms().ids)])
    rice_mill_batch_uom_id = fields.Many2one(
        related="company_id.rice_mill_batch_uom_id", readonly=False,
        domain=lambda self: [("id", "in", self.env["rice.mill.mixin"]._weight_uoms().ids)])
    rice_mill_loss_limit = fields.Float(related="company_id.rice_mill_loss_limit", readonly=False)
    group_rice_mill_job = fields.Boolean("Job Milling", implied_group="scidecs_rice_mill.group_job")
    group_rice_mill_cmr = fields.Boolean("Custom Milled Rice (CMR)", implied_group="scidecs_rice_mill.group_cmr")
