# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from ..models.compat import USER_GROUPS, check_access
from .common import MillCommon


@tagged("post_install", "-at_install")
class TestAccess(MillCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.operator = cls.mill_user("group_gate_operator", "gate_t")
        cls.user = cls.mill_user("group_mill_user", "mill_t")
        cls.manager = cls.mill_user("group_mill_manager", "manager_t")

    def test_operator(self):
        env = self.env(user=self.operator)
        gate = self.gate(1000, env=env)
        self.assertEqual(gate.state, "accepted")
        self.assertTrue(gate.read(["name", "net_kg", "partner_id", "location_id", "product_id"]))
        for model in ("rice.mill.purchase", "rice.mill.batch", "rice.mill.farmer.balance"):
            with self.assertRaises(AccessError):
                env[model].search([]).mapped("display_name")
                check_access(env[model], "read")
        with self.assertRaises(AccessError):
            gate.action_create_slip()
        self.slip(self.env["rice.mill.gate"].browse(gate.id), receive=False)
        with self.assertRaises(UserError):
            gate.action_reset()

    def test_operator_receives_and_delivers_customer_grain(self):
        contract = self.env["rice.mill.contract"].create({
            "type": "cmr", "partner_id": self.agent.id, "product_id": self.paddy.id})
        env = self.env(user=self.operator)
        gate = self.gate(1000, partner=self.agent, purpose="job_in", contract_id=contract.id, env=env)
        self.assertEqual(gate.state, "done")
        self.assertEqual(contract.received_qtl, 10)

    def test_rejection_limit_needs_manager(self):
        gate = self.gate(1000, quality={self.moisture: 23}, accept=False, env=self.env(user=self.user))
        with self.assertRaises(UserError):
            gate.action_accept()
        gate.with_user(self.manager).action_accept()
        self.assertEqual(gate.state, "accepted")

    def test_mill_user_full_flow(self):
        """A normal mill user, with no accounting rights, works from gate to dispatch."""
        env = self.env(user=self.user)
        slip = self.slip(self.gate(10000, env=env))
        self.assertEqual(slip.state, "received")
        with self.assertRaises(UserError):
            slip.action_settle()
        batch = self.batch([(slip.line_ids.lot_id, 100)], {self.rice: 65, self.husk: 35}, env=env)
        self.assertEqual(batch.state, "done")
        order = env["sale.order"].create({"partner_id": self.agent.id, "order_line": [
            (0, 0, {"product_id": self.rice.id, "product_uom_qty": 1000, "price_unit": 40})]})
        order.action_confirm()
        out = env["rice.mill.gate"].create({
            "purpose": "sale", "partner_id": self.agent.id, "picking_id": order.picking_ids.id,
            "product_id": self.rice.id, "gross_weight": 6000, "tare_weight": 5000})
        out.action_weighed()
        out.action_dispatch()
        self.assertEqual(order.order_line.qty_delivered, 1000)
        overview = env["rice.mill.overview"].create({})
        self.assertEqual(overview.received_today, 100)
        self.assertEqual(overview.dispatched_today, 10)
        self.assertEqual(overview.yield_week, 65)
        self.assertEqual(overview.to_settle, 1)
        self.assertTrue(overview.farmer_balance)
        for key in ("at_gate", "to_slip", "to_settle", "milling", "low_yield", "milled", "stock", "farmers", "late", "due"):
            action = overview.with_context(mill_list=key).action_open()
            env[action["res_model"]].search(action["domain"])
        with self.assertRaises(AccessError):
            self.season.with_user(self.user).market_fee_percent = 0
        with self.assertRaises(AccessError):
            self.recipe.with_user(self.user).tolerance = 0

    def test_mill_user_with_invoicing_settles(self):
        self.user.write({USER_GROUPS: [(4, self.env.ref("account.group_account_invoice").id)]})
        slip = self.slip(self.gate(1000, env=self.env(user=self.user)))
        slip.action_settle()
        self.assertEqual(slip.bill_id.state, "posted")

    def test_manager_runs_setup(self):
        env = self.env(user=self.manager)
        env["product.product"].sudo().search([("rice_mill_type", "=", "bran")]).sudo().write({"rice_mill_type": False})
        self.recipe.sudo().active = False
        env["rice.mill.setup.wizard"].create({"rice": True}).action_apply()
        env["rice.mill.season"].search([]).write({"commission_rate": 1})
        with self.assertRaises(AccessError):
            self.env(user=self.user)["rice.mill.setup.wizard"].create({"rice": True})

    def test_plain_employee_sees_nothing(self):
        employee = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "e", "login": "employee_t", USER_GROUPS: [(6, 0, [self.env.ref("base.group_user").id])]})
        for model in ("rice.mill.gate", "rice.mill.purchase", "rice.mill.batch", "rice.mill.contract",
                      "rice.mill.stock.report", "rice.mill.farmer.balance"):
            with self.assertRaises(AccessError):
                check_access(self.env[model].with_user(employee), "read")

    def test_companies_are_separate(self):
        other = self.setup_other_company()["company"] if hasattr(self, "setup_other_company") else (
            self.env["res.company"].create({"name": "Other Mill"}))
        stranger = self.mill_user("group_mill_manager", "other_t", other)
        gate = self.gate(1000)
        slip = self.slip(gate)
        batch = self.batch([(slip.line_ids.lot_id, 10)], {self.rice: 6, self.husk: 4})
        contract = self.env["rice.mill.contract"].create({
            "type": "job", "partner_id": self.agent.id, "product_id": self.paddy.id})
        env = self.env(user=stranger, context={"allowed_company_ids": other.ids})
        for record in (gate, gate.quality_line_ids, slip, slip.line_ids, batch, batch.input_ids, batch.output_ids,
                       contract, self.season, self.season.rate_ids, self.recipe, self.recipe.line_ids):
            self.assertFalse(env[record._name].search([("id", "in", record.ids)]), record._name)
            with self.assertRaises(AccessError):
                env[record._name].browse(record.ids).read(["company_id"])
        self.env.flush_all()
        self.assertFalse(env["rice.mill.stock.report"].search([]))
        self.assertFalse(env["rice.mill.farmer.balance"].search([]))
        overview = env["rice.mill.overview"].create({})
        self.assertEqual((overview.received_today, overview.milled_week, overview.farmer_balance), (0, 0, 0))
        self.assertFalse(overview.is_set_up)
        env["rice.mill.setup.wizard"].create({"rice": True}).action_apply()
        self.assertEqual(env["rice.mill.recipe"].search([]).company_id, other)
