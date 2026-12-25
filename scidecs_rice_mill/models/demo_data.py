# -*- coding: utf-8 -*-
"""Made-up demo mill, built by running the real screens' actions. Loaded only with Odoo demo data."""
import logging
from datetime import timedelta

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class RiceMillSetupDemo(models.AbstractModel):
    _inherit = "rice.mill.setup"

    @api.model
    def _load_demo(self):
        """Never lets a missing chart of accounts or a customised database stop the installation."""
        try:
            with self.env.cr.savepoint():
                self._demo_mill()
        except Exception:
            _logger.warning("Rice mill demo data was skipped", exc_info=True)

    @api.model
    def _demo_mill(self):
        env, company = self.env, self.env.company
        today = fields.Date.context_today(self)
        kg = env.ref("uom.product_uom_kgm")
        env["rice.mill.setup.wizard"].create({
            "rice": True, "flour": True, "rice_target": 64, "flour_target": 70, "tolerance": 1.5,
            "bag_weight": 0.6}).action_apply()
        Product, Partner = env["product.product"], env["res.partner"]

        def product(name):
            return Product.search([("name", "=", name), ("rice_mill_type", "!=", False)], limit=1)

        paddy, wheat, rice = product("Paddy"), product("Wheat"), product("Head Rice")
        varieties = env["rice.mill.variety"].create([{"name": n} for n in (
            "Demo Swarna", "Demo Mahamaya", "Demo Sharbati")])
        swarna, mahamaya, sharbati = varieties
        committee, agent, agency, trader, jobber = Partner.create([
            {"name": "Demo Market Committee"}, {"name": "Demo Agent Traders", "is_rice_mill_agent": True},
            {"name": "Demo State Agency"}, {"name": "Demo Rice Wholesaler"}, {"name": "Demo Job Customer"}])
        farmers = Partner.create([
            {"name": "Demo Farmer A", "is_rice_mill_farmer": True, "rice_mill_village": "Village One"},
            {"name": "Demo Farmer B", "is_rice_mill_farmer": True, "rice_mill_village": "Village One",
             "rice_mill_agent_id": agent.id},
            {"name": "Demo Farmer C", "is_rice_mill_farmer": True, "rice_mill_village": "Village Two"}])
        season = env["rice.mill.mixin"]._default_season()
        season.write({
            "market_fee_percent": 2, "market_partner_id": committee.id, "commission_rate": 1.5,
            "outturn_raw": 67, "outturn_parboiled": 68, "note": "Made-up demo rates. Enter your own.",
            "rate_ids": [(0, 0, {"product_id": paddy.id, "price": 2300}), (0, 0, {"product_id": wheat.id, "price": 2400})]})
        env.ref("scidecs_rice_mill.quality_moisture").write({"limit": 17, "method": "weight", "reject_limit": 22})
        env.ref("scidecs_rice_mill.quality_foreign").write({"limit": 2, "method": "weight"})
        env.ref("scidecs_rice_mill.quality_damaged").write({"limit": 4, "method": "price_percent"})
        bag = env["rice.mill.bag.type"].search([], limit=1)
        env["rice.mill.bag.move"].create({"bag_type_id": bag.id, "reason": "opening", "count": 1200,
                                          "date": today - timedelta(days=7)})
        grain_godown = env["stock.location"].search([("name", "=", "Grain Godown"), ("company_id", "=", company.id)], limit=1)
        goods_godown = env["stock.location"].search(
            [("name", "=", "Finished Goods Godown"), ("company_id", "=", company.id)], limit=1)
        recipes = {r.product_id: r for r in env["rice.mill.recipe"].search([("company_id", "=", company.id)])}
        rates = {"Head Rice": 3600, "Broken Rice": 2100, "Rice Bran": 2200, "Paddy Husk": 350,
                 "Atta": 3100, "Maida": 3300, "Suji": 3500, "Wheat Bran": 2300}
        targets = {"Broken Rice": 5, "Rice Bran": 7, "Paddy Husk": 21}
        for line in recipes[paddy].line_ids | recipes[wheat].line_ids:
            line.write({"value_rate": rates[line.product_id.name],
                        "target_percent": targets.get(line.product_id.name, line.target_percent)})

        def gate(partner, grain, variety, gross, tare, bags, moisture, foreign, vehicle, accept=True, **extra):
            slip = env["rice.mill.gate"].create({
                "partner_id": partner.id, "product_id": grain.id, "variety_id": variety.id, "vehicle_no": vehicle,
                "gross_weight": gross, "tare_weight": tare, "bag_type_id": bag.id, "bag_count": bags,
                "location_id": grain_godown.id, "weight_uom_id": kg.id, **extra})
            for line in slip.quality_line_ids:
                line.value = {"Moisture": moisture, "Foreign matter": foreign}.get(line.parameter_id.name, 1)
            slip.action_weighed()
            if accept:
                slip.action_accept()
            return slip

        def slip(gates, rate, **extra):
            result = env["rice.mill.purchase"].browse(gates.action_create_slip()["res_id"])
            result.line_ids.rate = rate
            if extra:
                result.write(extra)
            result.action_receive()
            return result

        def mill(grain, variety, lots, outputs, back=0, contract=None, finish=True):
            batch = env["rice.mill.batch"].create({
                "recipe_id": recipes[grain].id, "date": today - timedelta(days=back),
                "contract_id": contract.id if contract else False, "variety_id": variety.id,
                "input_ids": [(0, 0, {"lot_id": lot.id, "location_id": grain_godown.id, "quantity": qty})
                              for lot, qty in lots]})
            batch.action_start()
            for line in batch.output_ids:
                line.quantity = outputs.get(line.product_id.name, 0)
            if finish:
                batch.action_fill_loss()
                batch.action_done()
            return batch

        a1 = gate(farmers[0], paddy, swarna, 15180, 5060, 250, 18.5, 1.2, "DM 01 A 1001")
        a2 = gate(farmers[0], paddy, swarna, 12240, 5060, 180, 16.4, 1.0, "DM 01 A 1001")
        b1 = gate(farmers[1], paddy, mahamaya, 18960, 6180, 320, 17.0, 2.6, "DM 02 B 2002")
        c1 = gate(farmers[2], wheat, sharbati, 14320, 5240, 180, 11.2, 0.8, "DM 03 C 3003")
        slip_a = slip(a1 | a2, 2350, other_deduction=1200, other_note="Unloading labour")
        slip_b = slip(b1, 2320)
        slip_c = slip(c1, 2480)
        lot = {s: s.line_ids.lot_id for s in (slip_a, slip_b, slip_c)}
        mill(paddy, swarna, [(lot[slip_a][0], 80)],
             {"Head Rice": 51.6, "Broken Rice": 4.1, "Rice Bran": 5.7, "Paddy Husk": 17.0}, back=3)
        mill(paddy, mahamaya, [(lot[slip_b], 100)],
             {"Head Rice": 61.2, "Broken Rice": 8.3, "Rice Bran": 7.4, "Paddy Husk": 21.5}, back=2)
        mill(wheat, sharbati, [(lot[slip_c], 60)], {"Atta": 42.6, "Suji": 3.4, "Wheat Bran": 12.8}, back=1)

        cmr = env["rice.mill.contract"].create({
            "type": "cmr", "partner_id": agency.id, "reference": "DEMO/CMR/01", "product_id": paddy.id,
            "variety_id": swarna.id, "date_due": today + timedelta(days=20), "charge_rate": 20})
        paddy_in = gate(agency, paddy, swarna, 26150, 6150, 400, 16.8, 1.1, "DM 04 D 4004", purpose="job_in",
                        contract_id=cmr.id)
        cmr_lot = paddy_in.transfer_id.move_line_ids.lot_id
        mill(paddy, swarna, [(cmr_lot, 120)],
             {"Head Rice": 78.4, "Broken Rice": 5.6, "Rice Bran": 8.6, "Paddy Husk": 25.3}, contract=cmr)
        job = env["rice.mill.contract"].create({
            "type": "job", "partner_id": jobber.id, "product_id": paddy.id, "variety_id": mahamaya.id,
            "charge_rate": 110, "byproducts_to": "mill"})
        gate(jobber, paddy, mahamaya, 9200, 4180, 100, 16.0, 1.0, "DM 05 E 5005", purpose="job_in", contract_id=job.id)

        order = env["sale.order"].create({"partner_id": trader.id, "order_line": [(0, 0, {
            "product_id": rice.id, "product_uom_qty": 4000, "price_unit": 38})]})
        order.action_confirm()

        def dispatch(**vals):
            out = env["rice.mill.gate"].create({
                "gross_weight": 0, "tare_weight": 0, "weight_uom_id": kg.id, "location_id": goods_godown.id,
                "bag_type_id": bag.id, "product_id": rice.id, **vals})
            out.action_weighed()
            out.action_dispatch()
            return out

        dispatch(purpose="sale", partner_id=trader.id, picking_id=order.picking_ids[:1].id, vehicle_no="DM 06 F 6006",
                 gross_weight=9088, tare_weight=5040, bag_count=80)
        dispatch(purpose="job_out", partner_id=agency.id, contract_id=cmr.id, vehicle_no="DM 04 D 4004",
                 gross_weight=11210, tare_weight=6150, bag_count=100)
        env["rice.mill.bag.move"].create({"bag_type_id": bag.id, "partner_id": farmers[0].id, "reason": "issued", "count": 200})

        # Money: an advance set off on settlement, when the company has its accounts.
        journal = env["account.journal"].search([("type", "in", ("cash", "bank")), ("company_id", "=", company.id)], limit=1)
        if journal and env["account.journal"].search_count([("type", "=", "purchase"), ("company_id", "=", company.id)]):
            env["account.payment"].create({
                "partner_id": farmers[0].id, "amount": 50000, "payment_type": "outbound", "partner_type": "supplier",
                "journal_id": journal.id, "is_rice_mill_advance": True}).action_post()
            slip_a.action_settle()
            slip_b.action_settle()

        # Left open on purpose, so every screen shows a next step.
        gate(farmers[2], paddy, swarna, 13480, 5110, 200, 19.2, 1.4, "DM 07 G 7007")
        gate(farmers[1], paddy, mahamaya, 11820, 4980, 160, 23.0, 1.9, "DM 08 H 8008", accept=False)
        mill(paddy, mahamaya, [(lot[slip_b], 20)], {"Head Rice": 12.4, "Broken Rice": 1.2, "Rice Bran": 1.5}, finish=False)
