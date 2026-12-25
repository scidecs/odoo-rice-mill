# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import MillCommon


@tagged("post_install", "-at_install")
class TestContractDispatch(MillCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = cls.env["res.partner"].create({"name": "Agency T"})

    def contract(self, kind="cmr", **vals):
        return self.env["rice.mill.contract"].create({
            "type": kind, "partner_id": self.owner.id, "product_id": self.paddy.id, **vals})

    def receive(self, contract, kg):
        return self.gate(kg, partner=self.owner, purpose="job_in", contract_id=contract.id).transfer_id.move_line_ids.lot_id

    def out(self, kg, finish=True, **vals):
        gate = self.env["rice.mill.gate"].create({
            "gross_weight": kg + 5000, "tare_weight": 5000, "weight_uom_id": self.kg.id, "product_id": self.rice.id,
            "location_id": self.goods_godown.id, **vals})
        gate.action_weighed()
        if finish:
            gate.action_dispatch()
        return gate

    def deliver(self, contract, kg, **vals):
        return self.out(kg, purpose="job_out", contract_id=contract.id, partner_id=self.owner.id, **vals)

    def test_cmr_register(self):
        contract = self.contract()
        self.assertEqual(contract.outturn_percent, 67)
        lot = self.receive(contract, 20000)
        self.assertEqual(self.stock_kg(self.paddy, self.owner), 20000)
        self.assertEqual(self.stock_kg(self.paddy), 0, "The agency's paddy is never the mill's stock")
        self.assertEqual((contract.received_qtl, contract.due_qtl, contract.balance_qtl), (200, 134, 134))
        # 120 qtl at 69%: 80.4 is the agency's, the surplus 2.4 is the mill's
        self.batch([(lot, 120)], {self.rice: 82.8, self.husk: 37.2}, contract_id=contract.id)
        self.assertEqual((self.stock_kg(self.rice, self.owner), self.stock_kg(self.rice)), (8040, 240))
        self.assertEqual(self.stock_kg(self.husk), 3720, "By-products stay with the mill")
        self.assertEqual(self.stock_kg(self.paddy, self.owner), 8000)
        # 80 qtl at 60%: 48 made, 53.6 due, so all of it is the agency's and 5.6 comes from the mill
        self.batch([(lot, 80)], {self.rice: 48, self.husk: 32}, contract_id=contract.id)
        self.assertEqual(self.stock_kg(self.rice, self.owner), 12840)
        self.assertEqual((contract.milled_qtl, contract.grain_balance_qtl, contract.produced_qtl), (200, 0, 128.4))
        self.deliver(contract, 12900)
        self.assertEqual((self.stock_kg(self.rice, self.owner), self.stock_kg(self.rice)), (0, 180))
        self.assertEqual((contract.delivered_qtl, contract.balance_qtl), (129, 5))
        with self.assertRaises(UserError):
            self.deliver(contract, 501)
        with self.assertRaises(UserError):
            self.deliver(contract, 400)

    def test_cmr_parboiled_and_late(self):
        contract = self.contract(process="parboiled", date_due=fields.Date.today() - timedelta(days=1))
        self.assertEqual(contract.outturn_percent, 68)
        self.assertFalse(contract.is_late)
        self.receive(contract, 1000)
        self.assertTrue(contract.is_late)
        Contract = self.env["rice.mill.contract"]
        self.assertIn(contract, Contract.search([("is_late", "=", True)]))
        self.assertNotIn(contract, Contract.search([("is_late", "=", False)]))
        with self.assertRaises(ValidationError):
            contract.outturn_percent = 120

    def test_job_milling_and_invoice(self):
        contract = self.contract("job", charge_rate=110, byproducts_to="customer")
        lot = self.receive(contract, 5000)
        batch = self.batch([(lot, 50)], {self.rice: 32.5, self.bran: 4, self.husk: 13}, loss=0.5, contract_id=contract.id)
        self.assertEqual([self.stock_kg(p, self.owner) for p in (self.rice, self.bran, self.husk)], [3250, 400, 1300])
        self.assertEqual([self.stock_kg(p) for p in (self.rice, self.bran, self.husk)], [0, 0, 0])
        self.assertEqual(contract.due_qtl, 49.5)
        self.deliver(contract, 3250)
        self.assertEqual(contract.balance_qtl, 17)
        contract.action_invoice()
        self.assertEqual(batch.invoice_id.amount_untaxed, 5500)
        self.assertEqual(batch.invoice_id.partner_id, self.owner)
        with self.assertRaises(UserError):
            contract.action_invoice()
        batch.invoice_id.button_cancel()
        contract.action_invoice()
        self.assertEqual(batch.invoice_id.state, "draft")

    def test_own_grain_never_used_for_customer(self):
        own = self.lot_in_stock(1000)
        contract = self.contract("job")
        self.receive(contract, 1000)
        batch = self.batch([(own, 5)], {self.rice: 5}, contract_id=contract.id, finish=False)
        with self.assertRaises(UserError):
            batch.action_start()

    def test_contract_guards(self):
        contract = self.contract()
        with self.assertRaises(ValidationError):
            self.gate(100, partner=self.farmer, purpose="job_in", contract_id=contract.id)
        with self.assertRaises(ValidationError):
            self.batch([], {}, recipe=self.flour_recipe, contract_id=contract.id, finish=False)
        self.receive(contract, 1000)
        with self.assertRaises(UserError):
            contract.partner_id = self.farmer
        with self.assertRaises(UserError):
            contract.unlink()
        with self.assertRaises(UserError):
            contract.action_cancel()
        contract.action_close()
        with self.assertRaises(UserError):
            self.receive(contract, 1000)

    def order(self, kg, lines=1):
        order = self.env["sale.order"].create({"partner_id": self.owner.id, "order_line": [
            (0, 0, {"product_id": p.id, "product_uom_qty": kg, "price_unit": 40})
            for p in (self.rice, self.broken)[:lines]]})
        order.action_confirm()
        return order

    def test_sale_dispatch(self):
        lot = self.lot_in_stock(10000)
        self.batch([(lot, 100)], {self.rice: 65, self.husk: 35})
        order = self.order(3000)
        gate = self.out(2990, purpose="sale", partner_id=self.owner.id, picking_id=order.picking_ids.id,
                        bag_type_id=self.bag.id, bag_count=60)
        self.assertEqual(gate.net_kg, 2960, "Net of 60 bags of 0.5 kg")
        self.assertEqual(order.order_line.qty_delivered, 2960)
        self.assertEqual(order.picking_ids.mapped("state"), ["done"])
        self.assertEqual(self.stock_kg(self.rice), 3540)
        self.assertEqual(gate.bag_move_ids.quantity, -60)
        part = self.order(3000)
        self.out(2000, purpose="sale", partner_id=self.owner.id, picking_id=part.picking_ids.id, keep_backorder=True)
        self.assertEqual(part.order_line.qty_delivered, 2000)
        self.assertEqual(len(part.picking_ids.filtered(lambda p: p.state not in ("done", "cancel"))), 1)

    def test_sale_dispatch_guards(self):
        self.lot_in_stock(1000)
        order = self.order(3000)
        with self.assertRaises(UserError):
            self.out(3000, purpose="sale", partner_id=self.owner.id, picking_id=order.picking_ids.id)
        mixed = self.order(100, lines=2)
        with self.assertRaises(UserError):
            self.out(200, purpose="sale", partner_id=self.owner.id, picking_id=mixed.picking_ids.id)
        with self.assertRaises(UserError):
            self.out(200, purpose="sale", partner_id=self.owner.id)
