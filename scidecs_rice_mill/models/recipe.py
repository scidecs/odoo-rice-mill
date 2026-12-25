# -*- coding: utf-8 -*-
"""Milling recipe: which outputs a grain gives, the yield you aim for, and what each output is worth."""
from odoo import _
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .compat import sql_constraints
from .native_records import PRODUCT_TYPES

OUTPUT_KINDS = [("main", "Main product") if k[0] == "main" else k for k in PRODUCT_TYPES if k[0] != "grain"]


class RiceMillRecipe(models.Model):
    _name = "rice.mill.recipe"
    _description = "Milling Recipe"
    _order = "name"
    _check_company_auto = True

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    product_id = fields.Many2one("product.product", "Grain", required=True, check_company=True,
                                 domain=[("rice_mill_type", "=", "grain")])
    variety_id = fields.Many2one("rice.mill.variety", help="Leave empty when it suits every variety.")
    tolerance = fields.Float("Yield Tolerance (points)", digits=(16, 2), default=1.0,
                             help="Alert when the main product comes out this many points below its target.")
    line_ids = fields.One2many("rice.mill.recipe.line", "recipe_id", "Outputs", copy=True)
    main_target = fields.Float("Main Product Target %", digits=(16, 2), compute="_compute_targets", store=True)
    expected_loss = fields.Float("Expected Loss %", digits=(16, 2), compute="_compute_targets", store=True)
    note = fields.Text()

    @api.depends("line_ids.target_percent", "line_ids.kind")
    def _compute_targets(self):
        for recipe in self:
            total = sum(recipe.line_ids.mapped("target_percent"))
            recipe.main_target = sum(recipe.line_ids.filtered(lambda l: l.kind == "main").mapped("target_percent"))
            recipe.expected_loss = max(0.0, 100 - total) if total else 0.0

    @api.constrains("line_ids", "tolerance")
    def _check_lines(self):
        for recipe in self:
            if recipe.tolerance < 0:
                raise ValidationError(_("The tolerance cannot be negative."))
            if recipe.line_ids and "main" not in recipe.line_ids.mapped("kind"):
                raise ValidationError(_("A recipe needs at least one main product."))


class RiceMillRecipeLine(models.Model):
    _name = "rice.mill.recipe.line"
    _description = "Milling Recipe Output"
    _order = "sequence, id"

    recipe_id = fields.Many2one("rice.mill.recipe", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="recipe_id.company_id", store=True)
    currency_id = fields.Many2one(related="recipe_id.currency_id")
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one("product.product", "Output", required=True,
                                 domain=[("rice_mill_type", "not in", (False, "grain"))])
    kind = fields.Selection(OUTPUT_KINDS, "Type", compute="_compute_kind", store=True, readonly=False, required=True,
                            precompute=True)
    target_percent = fields.Float("Target %", digits=(16, 2))
    value_rate = fields.Monetary("Value per Quintal",
                                 help="Your own estimate. It values by-products and shares the grain cost over outputs.")
    location_id = fields.Many2one("stock.location", "Godown", domain="[('usage', '=', 'internal')]")

    sql_constraints(locals(), ("product_uniq", "unique(recipe_id, product_id)",
                               "Each output can be on the recipe only once."),
                    ("target_range", "CHECK(target_percent >= 0 AND target_percent <= 100)",
                     "A target must be between 0 and 100%."))

    @api.depends("product_id")
    def _compute_kind(self):
        for line in self:
            kind = line.product_id.rice_mill_type
            line.kind = kind if kind and kind != "grain" else line.kind or "other"
