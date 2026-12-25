# -*- coding: utf-8 -*-
"""Read-only reports: stock by lot, godown and variety, and what is owed to farmers."""
from odoo import fields, models, tools

from .compat import SQL_KG_PER_UOM
from .mill_mixin import WEIGHT_DIGITS
from .native_records import PRODUCT_TYPES


class RiceMillStockReport(models.Model):
    _name = "rice.mill.stock.report"
    _description = "Mill Stock by Lot, Godown and Variety"
    _auto = False
    _order = "in_date, id"
    _rec_name = "product_id"
    _depends = {
        "stock.quant": ["quantity", "reserved_quantity", "product_id", "lot_id", "location_id", "owner_id",
                        "in_date", "company_id"],
        "stock.lot": ["rice_mill_variety_id", "rice_mill_season_id"],
        "stock.location": ["usage"],
        "product.template": ["rice_mill_type", "uom_id"],
        "product.product": ["product_tmpl_id"],
        "uom.uom": ["factor"],
    }

    company_id = fields.Many2one("res.company", readonly=True)
    product_id = fields.Many2one("product.product", readonly=True)
    kind = fields.Selection(PRODUCT_TYPES, "Type", readonly=True)
    variety_id = fields.Many2one("rice.mill.variety", readonly=True)
    season_id = fields.Many2one("rice.mill.season", readonly=True)
    lot_id = fields.Many2one("stock.lot", "Lot", readonly=True)
    location_id = fields.Many2one("stock.location", "Godown", readonly=True)
    owner_id = fields.Many2one("res.partner", "Owner", readonly=True, help="Empty for the mill's own stock.")
    in_date = fields.Datetime("In Stock Since", readonly=True)
    quantity_kg = fields.Float("Weight (kg)", digits=(16, 2), readonly=True)
    quantity_qtl = fields.Float("Weight (qtl)", digits=WEIGHT_DIGITS, readonly=True)
    free_qtl = fields.Float("Free (qtl)", digits=WEIGHT_DIGITS, readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        # Only constants of this module are put into the statement.
        self.env.cr.execute("""
            CREATE VIEW %(view)s AS
            SELECT q.id, q.company_id, q.product_id, t.rice_mill_type AS kind, l.rice_mill_variety_id AS variety_id,
                   l.rice_mill_season_id AS season_id, q.lot_id, q.location_id, q.owner_id, q.in_date,
                   q.quantity * %(factor)s AS quantity_kg,
                   q.quantity * %(factor)s / 100 AS quantity_qtl,
                   (q.quantity - q.reserved_quantity) * %(factor)s / 100 AS free_qtl
              FROM stock_quant q
              JOIN stock_location loc ON loc.id = q.location_id AND loc.usage = 'internal'
              JOIN product_product p ON p.id = q.product_id
              JOIN product_template t ON t.id = p.product_tmpl_id AND t.rice_mill_type IS NOT NULL
              JOIN uom_uom u ON u.id = t.uom_id
              JOIN ir_model_data d ON d.module = 'uom' AND d.name = 'product_uom_kgm'
              JOIN uom_uom kg ON kg.id = d.res_id
              LEFT JOIN stock_lot l ON l.id = q.lot_id
             WHERE q.quantity <> 0
        """ % {"view": self._table, "factor": SQL_KG_PER_UOM})


class RiceMillFarmerBalance(models.Model):
    _name = "rice.mill.farmer.balance"
    _description = "Outstanding Farmer & Agent Balance"
    _auto = False
    _order = "balance desc, id"
    _rec_name = "partner_id"
    _depends = {
        "account.move.line": ["partner_id", "company_id", "account_id", "amount_residual", "parent_state",
                              "date_maturity", "date"],
        "account.account": ["account_type"],
        "res.partner": ["is_rice_mill_farmer", "is_rice_mill_agent", "rice_mill_village"],
        "rice.mill.purchase": ["bill_partner_id", "company_id", "amount_payable", "state"],
        "res.company": ["currency_id"],
    }

    partner_id = fields.Many2one("res.partner", "Farmer / Agent", readonly=True)
    village = fields.Char(readonly=True)
    company_id = fields.Many2one("res.company", readonly=True)
    currency_id = fields.Many2one("res.currency", readonly=True)
    unsettled = fields.Monetary("Slips Not Settled", readonly=True, help="In stock, but the bill is not made yet.")
    billed = fields.Monetary("Unpaid Bills", readonly=True)
    advances = fields.Monetary("Advances & Payments Open", readonly=True)
    balance = fields.Monetary("Balance to Pay", readonly=True,
                              help="Slips not settled plus unpaid bills, less open advances and payments.")
    oldest_date = fields.Date("Oldest Due", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE VIEW %s AS
            WITH entries AS (
                SELECT aml.partner_id, aml.company_id, 0 AS unsettled,
                       GREATEST(-aml.amount_residual, 0) AS billed,
                       GREATEST(aml.amount_residual, 0) AS advances,
                       CASE WHEN aml.amount_residual < 0 THEN COALESCE(aml.date_maturity, aml.date) END AS due
                  FROM account_move_line aml
                  JOIN account_account a ON a.id = aml.account_id AND a.account_type = 'liability_payable'
                 WHERE aml.parent_state = 'posted' AND aml.amount_residual <> 0
                UNION ALL
                SELECT COALESCE(bp.commercial_partner_id, bp.id), s.company_id, s.amount_payable, 0, 0, s.date
                  FROM rice_mill_purchase s JOIN res_partner bp ON bp.id = s.bill_partner_id
                 WHERE s.state = 'received'
            )
            SELECT MIN(p.id)::bigint * 1000 + e.company_id AS id, p.id AS partner_id, p.rice_mill_village AS village,
                   e.company_id, c.currency_id,
                   SUM(e.unsettled) AS unsettled, SUM(e.billed) AS billed, SUM(e.advances) AS advances,
                   SUM(e.unsettled) + SUM(e.billed) - SUM(e.advances) AS balance, MIN(e.due) AS oldest_date
              FROM entries e
              JOIN res_partner p ON p.id = e.partner_id
              JOIN res_company c ON c.id = e.company_id
             WHERE p.is_rice_mill_farmer OR p.is_rice_mill_agent
                OR EXISTS (SELECT 1 FROM rice_mill_purchase s WHERE s.bill_partner_id = p.id)
             GROUP BY p.id, e.company_id, c.currency_id
        """ % self._table)

    def action_open_entries(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": self.partner_id.display_name, "res_model": "rice.mill.purchase",
            "view_mode": "tree,form", "views": [(False, "tree"), (False, "form")],
            "domain": [("bill_partner_id.commercial_partner_id", "=", self.partner_id.id),
                       ("company_id", "=", self.company_id.id)],
        }
