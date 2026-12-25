# -*- coding: utf-8 -*-
from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from ..models.compat import STOCKED
from .common import MillCommon


@tagged("post_install", "-at_install")
class TestReportsDemo(MillCommon):

    def render(self, xmlid, records):
        html, kind = self.env["ir.actions.report"]._render_qweb_html(xmlid, records.ids)
        self.assertEqual(kind, "html")
        return html.decode()

    def test_reports(self):
        gate = self.gate(10000, quality={self.moisture: 19}, bag_type_id=self.bag.id, bag_count=100,
                         vehicle_no="TEST 1234")
        slip = self.slip(gate)
        batch = self.batch([(slip.line_ids.lot_id, 90)], {self.rice: 58, self.husk: 31}, loss=1)
        contract = self.env["rice.mill.contract"].create({
            "type": "cmr", "partner_id": self.agent.id, "product_id": self.paddy.id})
        self.gate(700, partner=self.agent, purpose="job_in", contract_id=contract.id)
        self.assertIn("TEST 1234", self.render("scidecs_rice_mill.gate_slip", gate))
        self.assertIn(slip.name, self.render("scidecs_rice_mill.purchase_slip", slip))
        self.assertIn(contract.name, self.render("scidecs_rice_mill.contract_statement", contract))
        register = self.env["rice.mill.daily.register"].create({})
        data = register._get_data()
        self.assertEqual((data["grain_qtl"], data["loss_qtl"]), (90, 1))
        self.assertEqual(sum(o[1] for o in data["outputs"]) + data["loss_qtl"], data["grain_qtl"])
        self.assertEqual(sum(data["incoming"].mapped("net_kg")), 9950 + 700)
        self.assertEqual(data["bags"][0]["closing"], 100)
        text = self.render("scidecs_rice_mill.daily_register", register)
        for part in (gate.name, slip.name, batch.name, "TEST 1234"):
            self.assertIn(part, text)
        self.assertTrue(register.action_print())

    def test_empty_register(self):
        day = fields.Date.to_date("2001-01-01")
        register = self.env["rice.mill.daily.register"].create({"date_from": day, "date_to": day})
        self.assertIn("Nothing.", self.render("scidecs_rice_mill.daily_register", register))
        register.date_to = fields.Date.to_date("2000-01-01")
        with self.assertRaises(UserError):
            register._get_data()

    def test_names_are_escaped(self):
        self.farmer.name = "<script>alert(1)</script>"
        gate = self.gate(1000)
        self.assertNotIn("<script>alert(1)", self.render("scidecs_rice_mill.gate_slip", gate))

    def test_stock_report_in_any_unit(self):
        self.lot_in_stock(1234)
        in_tonnes = self.env["product.product"].create({
            "name": "Paddy in tonnes", "rice_mill_type": "grain", **STOCKED,
            "tracking": "lot", "uom_id": self.tonne.id})
        self.lot_in_stock(5000, product=in_tonnes)
        self.env.flush_all()
        Report = self.env["rice.mill.stock.report"]
        for product, kg in ((self.paddy, 1234), (in_tonnes, 5000)):
            line = Report.search([("product_id", "=", product.id), ("company_id", "=", self.company.id)])
            self.assertAlmostEqual(line.quantity_kg, kg, 2)
            self.assertAlmostEqual(line.quantity_qtl, kg / 100, 3)
            self.assertEqual((line.variety_id, line.location_id), (self.variety, self.grain_godown))

    def test_demo_mill_runs(self):
        """The demo data goes through the same buttons, so it must run without a skipped step."""
        self.season.rate_ids.unlink()
        self.env["rice.mill.setup"]._demo_mill()
        cmr = self.env["rice.mill.contract"].search([("reference", "=", "DEMO/CMR/01")])
        self.assertEqual((cmr.received_qtl, cmr.due_qtl), (197.6 if self.bag.empty_weight == 0.6 else 198, cmr.due_qtl))
        self.assertTrue(cmr.delivered_qtl)
        slip = self.env["rice.mill.purchase"].search([("partner_id.name", "=", "Demo Farmer A")])
        self.assertEqual(slip.state, "billed", "Settled, with the advance set off")
        self.assertAlmostEqual(slip.bill_id.amount_total - slip.bill_id.amount_residual, 50000, 2)
        self.assertTrue(self.env["rice.mill.batch"].search([("low_yield", "=", True)]))

    def test_views_open(self):
        for model in [m for m in self.env if m.startswith("rice.mill.") and self.env[m]._auto and not self.env[m]._abstract]:
            for view in self.env["ir.ui.view"].search([("model", "=", model)]):
                self.env[model].get_view(view.id, view.type)
