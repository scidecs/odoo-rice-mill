# -*- coding: utf-8 -*-
"""What the mill adds to Odoo's own products, contacts, lots and payments."""
from odoo import _
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .compat import STOCKED, same_uom_family

PRODUCT_TYPES = [
    ("grain", "Grain (paddy, wheat)"),
    ("main", "Main product (rice, atta, maida)"),
    ("broken", "Broken rice"),
    ("bran", "Bran"),
    ("husk", "Husk"),
    ("other", "Other by-product"),
]


class ProductTemplate(models.Model):
    _inherit = "product.template"

    rice_mill_type = fields.Selection(PRODUCT_TYPES, "Mill Product", index=True,
                                      help="Makes the product available in the Rice Mill app.")

    @api.model
    def default_get(self, fields_list):
        """A product added from the Rice Mill menu is kept in stock, whatever Odoo version calls that."""
        values = super().default_get(fields_list)
        if self.env.context.get("default_rice_mill_type"):
            values.update({name: value for name, value in STOCKED.items() if name in fields_list})
        return values

    @api.constrains("rice_mill_type", "uom_id")
    def _check_rice_mill_uom(self):
        kg = self.env.ref("uom.product_uom_kgm")
        for product in self:
            if product.rice_mill_type and not same_uom_family(product.uom_id, kg):
                raise ValidationError(_(
                    "%s is a mill product, so its unit must be a weight such as kg, quintal or tonne.", product.name))


class ResPartner(models.Model):
    _inherit = "res.partner"

    is_rice_mill_farmer = fields.Boolean("Farmer / Grain Seller")
    is_rice_mill_agent = fields.Boolean("Commission Agent")
    rice_mill_agent_id = fields.Many2one("res.partner", "Usual Agent", domain=[("is_rice_mill_agent", "=", True)])
    rice_mill_village = fields.Char("Village")


class StockLot(models.Model):
    _inherit = "stock.lot"

    rice_mill_variety_id = fields.Many2one("rice.mill.variety", "Variety", index=True)
    rice_mill_season_id = fields.Many2one("rice.mill.season", "Season")


class AccountPayment(models.Model):
    _inherit = "account.payment"

    is_rice_mill_advance = fields.Boolean("Farmer / Agent Advance", readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        payments = super().create(vals_list)
        # Without an outstanding account Odoo makes no journal entry, and there would be nothing to
        # set against the farmer's bill. Such an advance goes straight to the cash or bank account.
        for payment in payments.filtered("is_rice_mill_advance"):
            if not payment.outstanding_account_id and payment.state == "draft":
                payment.outstanding_account_id = payment.journal_id.default_account_id
        return payments

    def action_post(self):
        for payment in self.filtered(lambda p: p.is_rice_mill_advance and not p.outstanding_account_id):
            payment.outstanding_account_id = payment.journal_id.default_account_id
        return super().action_post()
