# -*- coding: utf-8 -*-
from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..models.compat import USER_GROUPS


class MillCommon(AccountTestInvoicingCommon):
    """A company with accounts, set up through the wizard, and a season with every rate filled in."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.env.user.write({USER_GROUPS: [(4, cls.env.ref("scidecs_rice_mill.group_mill_manager").id)]})
        cls.env["rice.mill.setup.wizard"].create({
            "rice": True, "flour": True, "rice_target": 65, "flour_target": 70, "tolerance": 1, "bag_weight": 0.5,
        }).action_apply()
        cls.kg = cls.env.ref("uom.product_uom_kgm")
        cls.quintal = cls.env.ref("scidecs_rice_mill.uom_quintal")
        cls.tonne = cls.env.ref("uom.product_uom_ton")
        cls.paddy, cls.wheat, cls.rice, cls.broken, cls.bran, cls.husk, cls.atta = [
            cls.env["product.product"].search([("name", "=", n), ("rice_mill_type", "!=", False)], limit=1)
            for n in ("Paddy", "Wheat", "Head Rice", "Broken Rice", "Rice Bran", "Paddy Husk", "Atta")]
        Recipe = cls.env["rice.mill.recipe"].search([("company_id", "=", cls.company.id)])
        cls.recipe = Recipe.filtered(lambda r: r.product_id == cls.paddy)
        cls.flour_recipe = Recipe.filtered(lambda r: r.product_id == cls.wheat)
        cls.variety = cls.env["rice.mill.variety"].create({"name": "Test Variety"})
        cls.bag = cls.env["rice.mill.bag.type"].search([], limit=1)
        cls.bag.empty_weight = 0.5
        Location = cls.env["stock.location"]
        cls.grain_godown, cls.goods_godown = [Location.search([
            ("name", "=", n), ("company_id", "=", cls.company.id)], limit=1)
            for n in ("Grain Godown", "Finished Goods Godown")]
        cls.farmer = cls.env["res.partner"].create({"name": "Farmer T", "is_rice_mill_farmer": True})
        cls.agent = cls.env["res.partner"].create({"name": "Agent T", "is_rice_mill_agent": True})
        cls.committee = cls.env["res.partner"].create({"name": "Committee T"})
        cls.season = cls.env["rice.mill.mixin"]._default_season()
        cls.season.write({
            "market_fee_percent": 2, "market_partner_id": cls.committee.id, "commission_rate": 1,
            "outturn_raw": 67, "outturn_parboiled": 68,
            "rate_ids": [(0, 0, {"product_id": cls.paddy.id, "price": 2300})]})
        cls.moisture = cls.env.ref("scidecs_rice_mill.quality_moisture")
        cls.damaged = cls.env.ref("scidecs_rice_mill.quality_damaged")
        cls.moisture.write({"limit": 17, "method": "weight", "factor": 1, "reject_limit": 22})
        cls.damaged.write({"limit": 3, "method": "price_percent", "factor": 1})

    @classmethod
    def mill_user(cls, group, login, company=None):
        company = company or cls.company
        return cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": login, "login": login, "email": login + "@example.com", "company_id": company.id,
            "company_ids": [(6, 0, company.ids)],
            USER_GROUPS: [(6, 0, [cls.env.ref("base.group_user").id, cls.env.ref("scidecs_rice_mill." + group).id])]})

    @classmethod
    def gate(cls, net_kg, partner=None, product=None, quality=None, accept=True, env=None, **vals):
        """Incoming slip whose net weight is ``net_kg``, without bags unless given."""
        slip = (env or cls.env)["rice.mill.gate"].create({
            "partner_id": (partner or cls.farmer).id, "product_id": (product or cls.paddy).id,
            "variety_id": cls.variety.id, "location_id": cls.grain_godown.id, "weight_uom_id": cls.kg.id,
            "gross_weight": net_kg + 5000, "tare_weight": 5000, **vals})
        for parameter, value in (quality or {}).items():
            slip.quality_line_ids.filtered(lambda l: l.parameter_id == parameter).value = value
        slip.action_weighed()
        if accept:
            slip.action_accept()
        return slip

    @classmethod
    def slip(cls, gates, rate=2400, receive=True, **vals):
        slip = gates.env["rice.mill.purchase"].browse(gates.action_create_slip()["res_id"])
        slip.line_ids.write({"rate": rate})
        if vals:
            slip.write(vals)
        if receive:
            slip.action_receive()
        return slip

    @classmethod
    def lot_in_stock(cls, kg, **vals):
        return cls.slip(cls.gate(kg, **vals)).line_ids.lot_id

    @classmethod
    def batch(cls, inputs, outputs, loss=0, finish=True, recipe=None, env=None, **vals):
        """Weights in quintal unless ``weight_uom_id`` is given."""
        batch = (env or cls.env)["rice.mill.batch"].create({
            "recipe_id": (recipe or cls.recipe).id, "variety_id": cls.variety.id, "loss": loss,
            "input_ids": [(0, 0, {"lot_id": lot.id, "location_id": cls.grain_godown.id, "quantity": q})
                          for lot, q in inputs], **vals})
        for line in batch.output_ids:
            line.quantity = outputs.get(line.product_id, 0)
        if finish:
            batch.action_start()
            batch.action_done()
        return batch

    @classmethod
    def stock_kg(cls, product, owner=False, location=None):
        domain = [("product_id", "=", product.id), ("location_id.usage", "=", "internal"),
                  ("owner_id", "=", owner.id if owner else False), ("company_id", "=", cls.company.id)]
        if location:
            domain.append(("location_id", "=", location.id))
        return round(sum(cls.env["stock.quant"].search(domain).mapped("quantity")), 2)
