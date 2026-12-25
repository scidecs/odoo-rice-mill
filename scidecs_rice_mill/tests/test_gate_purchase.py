# -*- coding: utf-8 -*-
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import MillCommon


@tagged("post_install", "-at_install")
class TestGatePurchase(MillCommon):

    def test_net_weight_and_units(self):
        slip = self.gate(10000, accept=False, bag_type_id=self.bag.id, bag_count=200)
        self.assertEqual(slip.net_kg, 9900, "200 bags of 0.5 kg are taken off")
        tonnes = self.env["rice.mill.gate"].create({
            "partner_id": self.farmer.id, "product_id": self.paddy.id, "weight_uom_id": self.tonne.id,
            "gross_weight": 15.25, "tare_weight": 5.13})
        self.assertAlmostEqual(tonnes.net_kg, 10120, 3)
        self.assertAlmostEqual(tonnes.net_weight, 10.12, 5)
        quintals = tonnes.copy({"weight_uom_id": self.quintal.id})
        quintals.write({"gross_weight": 152.5, "tare_weight": 51.3})
        self.assertAlmostEqual(quintals.net_kg, 10120, 3)

    def test_bad_input(self):
        Gate = self.env["rice.mill.gate"]
        base = {"partner_id": self.farmer.id, "product_id": self.paddy.id}
        with self.assertRaises(UserError):
            Gate.create({**base, "gross_weight": 100, "tare_weight": 200}).action_weighed()
        with self.assertRaises(UserError):
            Gate.create({"product_id": self.paddy.id, "gross_weight": 200, "tare_weight": 100}).action_weighed()
        with self.assertRaises(ValidationError):
            Gate.create({**base, "gross_weight": -5})
        with self.assertRaises(UserError):
            Gate.create({**base, "gross_weight": 200, "tare_weight": 100}).action_accept()
        with self.assertRaises(UserError):
            Gate.create({**base, "gross_weight": 200, "tare_weight": 190, "bag_type_id": self.bag.id,
                         "bag_count": 100}).action_weighed()
        with self.assertRaises(ValidationError):
            self.gate(1000, quality={self.moisture: -1})

    def test_quality_deductions(self):
        slip = self.gate(10000, quality={self.moisture: 19, self.damaged: 4.5})
        self.assertEqual(slip.weight_deduction_percent, 2)
        self.assertEqual(slip.payable_kg, 9800)
        self.assertEqual(slip.price_deduction_percent, 1.5)
        self.moisture.write({"limit": 14, "factor": 3})
        self.assertEqual(slip.payable_kg, 9800, "A new rule does not change an old slip")
        self.assertEqual(self.gate(10000, quality={self.moisture: 16}).payable_kg, 9400)

    def test_minimum_rule_and_amount(self):
        gluten = self.env["rice.mill.quality.parameter"].create({
            "name": "Gluten", "direction": "min", "limit": 8, "method": "price_amount", "factor": 10,
            "product_ids": [(6, 0, self.wheat.ids)]})
        paddy = self.gate(1000)
        self.assertNotIn(gluten, paddy.quality_line_ids.parameter_id)
        wheat = self.env["rice.mill.gate"].with_context(default_product_id=self.wheat.id).create({
            "partner_id": self.farmer.id, "gross_weight": 6000, "tare_weight": 5000})
        line = wheat.quality_line_ids.filtered(lambda l: l.parameter_id == gluten)
        self.assertEqual(wheat.price_deduction_amount, 0, "Not tested is not a failure")
        line.value = 6.5
        self.assertEqual(wheat.price_deduction_amount, 15)

    def test_accepted_slip_is_closed(self):
        slip = self.gate(1000)
        with self.assertRaises(UserError):
            slip.gross_weight = 9000
        with self.assertRaises(UserError):
            slip.quality_line_ids[0].value = 5
        with self.assertRaises(UserError):
            slip.quality_line_ids[0].unlink()
        with self.assertRaises(UserError):
            slip.unlink()
        rejected = self.gate(1000, accept=False)
        rejected.action_reject()
        self.assertEqual(rejected.state, "rejected")
        self.assertFalse(rejected.transfer_id)

    def test_purchase_values(self):
        """10,000 kg, 2% weight cut, 1.5% price cut at 2,400: 98 qtl x 2,364 = 231,672."""
        gate = self.gate(10000, quality={self.moisture: 19, self.damaged: 4.5})
        slip = self.slip(gate, agent_id=self.agent.id, other_deduction=672, receive=False)
        self.assertAlmostEqual(slip.grain_value, 231672, 2)
        self.assertAlmostEqual(slip.market_fee, 4633.44, 2)
        self.assertAlmostEqual(slip.commission, 2316.72, 2)
        self.assertAlmostEqual(slip.amount_payable, 231000, 2, "Fee and commission are on top by default")
        self.assertAlmostEqual(slip.mill_cost, 237950.16, 2)
        slip.write({"market_fee_borne": "farmer", "commission_borne": "farmer"})
        self.assertAlmostEqual(slip.amount_payable, 224049.84, 2)
        self.assertAlmostEqual(slip.mill_cost, 231000, 2)
        slip.rate_uom_id = self.tonne
        slip.line_ids.write({"rate": 24000})
        self.assertAlmostEqual(slip.grain_value, 231672, 2, "The same price per tonne")
        slip.write({"commission_type": "quintal", "commission_rate": 5})
        self.assertAlmostEqual(slip.commission, 490, 2)

    def test_reference_price_warning(self):
        gate = self.gate(1000)
        slip = self.slip(gate, rate=2200, receive=False)
        self.assertEqual(slip.line_ids.reference_rate, 2300)
        self.assertTrue(slip.below_reference)
        slip.line_ids.rate = 2300
        self.assertFalse(slip.below_reference)

    def test_receive_puts_physical_weight_in_stock(self):
        gate = self.gate(10000, quality={self.moisture: 19}, bag_type_id=self.bag.id, bag_count=100)
        self.assertEqual(self.stock_kg(self.paddy), 0)
        slip = self.slip(gate)
        self.assertEqual(slip.purchase_order_id.state, "purchase")
        self.assertEqual(self.stock_kg(self.paddy, location=self.grain_godown), 9950, "What was weighed, not what is paid")
        lot = slip.line_ids.lot_id
        self.assertEqual((lot.name, lot.rice_mill_variety_id), (gate.name, self.variety))
        self.assertEqual(gate.state, "done")
        self.assertEqual(gate.transfer_id.state, "done")
        self.assertEqual(gate.bag_move_ids.quantity, 100)
        self.assertAlmostEqual(slip.purchase_order_id.amount_untaxed, slip.grain_value, 2)
        with self.assertRaises(UserError):
            slip.line_ids.rate = 1
        with self.assertRaises(UserError):
            slip.other_deduction = 1
        with self.assertRaises(UserError):
            slip.action_receive()
        with self.assertRaises(UserError):
            slip.unlink()

    def test_two_loads_one_slip(self):
        gates = self.gate(3333) | self.gate(4567)
        slip = self.slip(gates, rate=2333.33)
        self.assertEqual(self.stock_kg(self.paddy), 7900)
        self.assertEqual(len(slip.line_ids.lot_id), 2)
        slip.action_settle()
        self.assertEqual(slip.bill_id.amount_untaxed, slip.amount_payable)

    def test_load_on_one_slip_only(self):
        gate = self.gate(1000)
        slip = self.slip(gate, receive=False)
        with self.assertRaises(UserError):
            gate.action_create_slip()
        with self.assertRaises(UserError):
            gate.action_reset()
        with self.assertRaises(ValidationError):
            self.env["rice.mill.purchase"].create({"partner_id": self.farmer.id,
                                                   "line_ids": [(0, 0, {"gate_id": gate.id})]})
        slip.action_cancel()
        again = self.slip(gate, receive=False)
        with self.assertRaises(ValidationError):
            slip.action_draft()
        self.assertTrue(again)

    def test_direct_slip_without_gate(self):
        slip = self.env["rice.mill.purchase"].create({"partner_id": self.farmer.id, "line_ids": [(0, 0, {
            "product_id": self.paddy.id, "net_kg": 150, "rate": 2300, "location_id": self.grain_godown.id})]})
        self.assertEqual(slip.grain_value, 3450)
        slip.action_receive()
        self.assertEqual(slip.line_ids.lot_id.name, slip.name)
        self.assertEqual(self.stock_kg(self.paddy), 150)

    def test_settlement_bill_fees_and_advance(self):
        cash = self.company_data["default_journal_cash"]
        advance = self.env["account.payment"].create({
            "partner_id": self.farmer.id, "amount": 50000, "payment_type": "outbound", "partner_type": "supplier",
            "journal_id": cash.id, "is_rice_mill_advance": True})
        advance.action_post()
        self.assertTrue(advance.move_id, "An advance must reach the books, or it could not be set off")
        slip = self.slip(self.gate(10000), agent_id=self.agent.id, commission_borne="farmer", other_deduction=1000,
                         receive=False)
        self.assertEqual(slip.advance_open, 50000)
        # 240,000 - 1,000 - 2,400 commission
        self.assertEqual(slip.amount_payable, 236600)
        self.assertEqual(slip.amount_to_pay, 186600)
        slip.action_receive()
        balance = self.env["rice.mill.farmer.balance"].search([("partner_id", "=", self.farmer.id)])
        self.assertEqual((balance.unsettled, balance.advances, balance.balance), (236600, 50000, 186600))
        slip.action_settle()
        self.assertEqual(slip.bill_id.state, "posted")
        self.assertEqual(slip.bill_id.amount_total, 236600)
        self.assertEqual(slip.bill_id.amount_residual, 186600)
        self.assertEqual((slip.amount_to_pay, slip.advance_open), (186600, 0))
        self.env.invalidate_all()
        balance = self.env["rice.mill.farmer.balance"].search([("partner_id", "=", self.farmer.id)])
        self.assertEqual((balance.unsettled, balance.billed, balance.balance), (0, 186600, 186600))
        fees = self.env["account.move"].search([("is_rice_mill_charges", "=", True)])
        self.assertEqual({(m.partner_id, m.amount_total, m.state) for m in fees},
                         {(self.committee, 4800, "draft"), (self.agent, 2400, "draft")})
        second = self.slip(self.gate(1000), rate=2400)
        second.action_settle()
        fee = self.env["account.move"].search(
            [("is_rice_mill_charges", "=", True), ("partner_id", "=", self.committee.id)])
        self.assertEqual((len(fee), fee.amount_total), (1, 5280), "Collected on the same draft bill")

    def test_advance_left_alone_when_asked(self):
        self.env["account.payment"].create({
            "partner_id": self.agent.id, "amount": 500, "payment_type": "outbound", "partner_type": "supplier",
            "journal_id": self.company_data["default_journal_bank"].id, "is_rice_mill_advance": True}).action_post()
        slip = self.slip(self.gate(1000), agent_id=self.agent.id, pay_to="agent", adjust_advances=False)
        slip.action_settle()
        self.assertEqual(slip.bill_id.partner_id, self.agent)
        self.assertEqual(slip.bill_id.amount_residual, slip.bill_id.amount_total)
        self.assertEqual(slip.advance_open, 500)

    def test_slip_bad_input(self):
        gate = self.gate(1000)
        slip = self.slip(gate, receive=False)
        with self.assertRaises(ValidationError):
            slip.line_ids.rate = -1
        with self.assertRaises(ValidationError):
            slip.line_ids.deduction_kg = 2000
        with self.assertRaises(ValidationError):
            slip.pay_to = "agent"
        slip.other_deduction = 999999
        with self.assertRaises(UserError):
            slip.action_receive()
        slip.other_deduction = 0
        self.season.market_partner_id = False
        with self.assertRaises(UserError):
            slip.action_receive()
        with self.assertRaises(UserError):
            self.env["rice.mill.purchase"].create({"partner_id": self.farmer.id}).action_receive()

    def test_bag_entries(self):
        gate = self.gate(1000, bag_type_id=self.bag.id, bag_count=20)
        self.slip(gate)
        with self.assertRaises(UserError):
            gate.bag_move_ids.unlink()
        with self.assertRaises(UserError):
            gate.bag_move_ids.count = 5
        Move = self.env["rice.mill.bag.move"]
        self.assertEqual(Move.create({"bag_type_id": self.bag.id, "reason": "issued", "count": 8}).quantity, -8)
        with self.assertRaises(ValidationError):
            Move.create({"bag_type_id": self.bag.id, "reason": "dispatch", "count": 8})
