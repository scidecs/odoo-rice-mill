# -*- coding: utf-8 -*-
"""Quick set-up: products, godowns, a recipe and a season, so the first slip can be written at once."""
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .compat import STOCKED, USER_GROUPS, uom_child_values

MODULE = "scidecs_rice_mill"


class RiceMillSetup(models.AbstractModel):
    _name = "rice.mill.setup"
    _description = "Rice Mill: records that differ between Odoo versions"

    @api.model
    def _install(self):
        """Called from data on install and upgrade. Safe to run again."""
        if not self.env.ref(MODULE + ".uom_quintal", raise_if_not_found=False):
            quintal = self.env["uom.uom"].create(
                uom_child_values("Quintal", 100.0, self.env.ref("uom.product_uom_kgm")))
            self.env["ir.model.data"].create({
                "module": MODULE, "name": "uom_quintal", "model": "uom.uom", "res_id": quintal.id, "noupdate": True})
            # First install only: whoever runs the database can open the app at once.
            manager = self.env.ref(MODULE + ".group_mill_manager")
            admins = self.env.ref("base.user_root") | self.env.ref("base.user_admin")
            admins.write({USER_GROUPS: [(4, manager.id)]})
        groups = [self.env.ref("%s.%s" % (MODULE, name)) for name in (
            "group_gate_operator", "group_mill_user", "group_mill_manager")]
        # Odoo 17 has no such group: there the stock manager may create products.
        products = self.env.ref("product.group_product_manager", raise_if_not_found=False)
        if products:
            groups[-1].implied_ids = [(4, products.id)]
        category = self.env.ref(MODULE + ".module_category_rice_mill")
        if "privilege_id" in self.env["res.groups"]._fields:
            privilege = self.env.ref(MODULE + ".privilege_rice_mill", raise_if_not_found=False)
            if not privilege:
                privilege = self.env["res.groups.privilege"].create(
                    {"name": "Rice & Flour Mill", "category_id": category.id})
                self.env["ir.model.data"].create({
                    "module": MODULE, "name": "privilege_rice_mill", "model": "res.groups.privilege",
                    "res_id": privilege.id, "noupdate": True})
            for group in groups:
                group.privilege_id = privilege
        else:
            for group in groups:
                group.category_id = category


class RiceMillSetupWizard(models.TransientModel):
    _name = "rice.mill.setup.wizard"
    _description = "Rice Mill Quick Set-up"

    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    rice = fields.Boolean("Rice Mill", default=True)
    flour = fields.Boolean("Flour Mill")
    rice_target = fields.Float("Head Rice Target %", digits=(16, 2),
                               help="Your own target yield. Leave 0 for no alert.")
    flour_target = fields.Float("Atta Target %", digits=(16, 2), help="Your own target yield. Leave 0 for no alert.")
    tolerance = fields.Float("Yield Tolerance (points)", default=1.0, digits=(16, 2))
    godowns = fields.Boolean("Separate Godowns", default=True,
                             help="Creates Grain, Finished Goods and By-product godowns inside your warehouse.")
    bag_weight = fields.Float("Empty Bag Weight (kg)", digits=(16, 3))
    season_name = fields.Char("Season", required=True, default=lambda self: self._season_defaults()[0])
    date_start = fields.Date("Season Starts", required=True, default=lambda self: self._season_defaults()[1])
    date_end = fields.Date("Season Ends", required=True, default=lambda self: self._season_defaults()[2])

    @api.model
    def _season_defaults(self):
        """The Indian financial year around today."""
        today = fields.Date.context_today(self)
        year = today.year if today.month >= 4 else today.year - 1
        return ("%d-%02d" % (year, (year + 1) % 100), today.replace(year=year, month=4, day=1),
                today.replace(year=year + 1, month=3, day=31))

    @api.constrains("rice_target", "flour_target", "tolerance", "bag_weight")
    def _check_values(self):
        for wizard in self:
            if min(wizard.rice_target, wizard.flour_target, wizard.tolerance, wizard.bag_weight) < 0 or max(
                    wizard.rice_target, wizard.flour_target) > 100:
                raise ValidationError(self.env._("Targets must be between 0 and 100%, and weights not negative."))

    def _product(self, name, kind):
        """The company's or shared product of that name and type, created when missing."""
        Product = self.env["product.product"]
        found = Product.search([("name", "=", name), ("rice_mill_type", "=", kind),
                                ("company_id", "in", (False, self.company_id.id))], limit=1)
        return found or Product.create({
            "name": name, "rice_mill_type": kind, "tracking": "lot", **STOCKED,
            "uom_id": self.env.ref("uom.product_uom_kgm").id, "purchase_method": "receive",
            "sale_ok": kind != "grain", "purchase_ok": True, "list_price": 0,
            # No tax is assumed: the right rate depends on the product and how it is packed.
            "taxes_id": [(5, 0, 0)], "supplier_taxes_id": [(5, 0, 0)],
        })

    def _godown(self, name):
        warehouse = self.env["stock.warehouse"].search([("company_id", "=", self.company_id.id)], limit=1)
        if not warehouse:
            raise UserError(self.env._("Create a warehouse for %s first.", self.company_id.display_name))
        stock = warehouse.lot_stock_id
        if not self.godowns:
            return stock
        Location = self.env["stock.location"]
        return Location.search([("location_id", "=", stock.id), ("name", "=", name)], limit=1) or Location.create({
            "name": name, "location_id": stock.id, "usage": "internal", "company_id": self.company_id.id})

    def _recipe(self, name, grain, outputs):
        Recipe = self.env["rice.mill.recipe"]
        if Recipe.search_count([("company_id", "=", self.company_id.id), ("product_id", "=", grain.id)]):
            return
        finished, side = self._godown("Finished Goods Godown"), self._godown("By-product Godown")
        Recipe.create({
            "name": name, "company_id": self.company_id.id, "product_id": grain.id, "tolerance": self.tolerance,
            "line_ids": [(0, 0, {
                "sequence": index * 10, "product_id": self._product(product, kind).id, "kind": kind,
                "target_percent": target, "location_id": (finished if kind == "main" else side).id,
            }) for index, (product, kind, target) in enumerate(outputs, 1)],
        })

    def action_apply(self):
        self.ensure_one()
        if not self.rice and not self.flour:
            raise UserError(self.env._("Choose rice mill, flour mill or both."))
        self = self.with_company(self.company_id)
        self._godown("Grain Godown")
        if self.rice:
            self._recipe(self.env._("Paddy to rice"), self._product("Paddy", "grain"), [
                ("Head Rice", "main", self.rice_target), ("Broken Rice", "broken", 0), ("Rice Bran", "bran", 0),
                ("Paddy Husk", "husk", 0)])
        if self.flour:
            self._recipe(self.env._("Wheat to flour"), self._product("Wheat", "grain"), [
                ("Atta", "main", self.flour_target), ("Maida", "main", 0), ("Suji", "main", 0),
                ("Wheat Bran", "bran", 0)])
        Season = self.env["rice.mill.season"]
        if not Season.search_count([("company_id", "=", self.company_id.id), ("date_start", "<=", self.date_end),
                                    ("date_end", ">=", self.date_start)]):
            Season.create({"name": self.season_name, "company_id": self.company_id.id,
                           "date_start": self.date_start, "date_end": self.date_end})
        if not self.env["rice.mill.bag.type"].search_count([]):
            self.env["rice.mill.bag.type"].create({"name": "Gunny bag", "empty_weight": self.bag_weight})
        return self.env["rice.mill.overview"].action_overview()
