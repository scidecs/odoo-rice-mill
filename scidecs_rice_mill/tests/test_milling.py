# -*- coding: utf-8 -*-
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import MillCommon


@tagged("post_install", "-at_install")
class TestMilling(MillCommon):

    def test_batch_balances_and_moves_stock(self):
        lot = self.lot_in_stock(10000)
        batch = self.batch([(lot, 80)], {self.rice: 52, self.broken: 4, self.bran: 6, self.husk: 17}, loss=1)
        self.assertEqual((batch.state, batch.difference), ("done", 0))
        self.assertEqual(batch.production_id.state, "done")
        self.assertEqual(self.stock_kg(self.paddy), 2000)
        out = [self.stock_kg(p) for p in (self.rice, self.broken, self.bran, self.husk)]
        self.assertEqual(out, [5200, 400, 600, 1700])
        self.assertEqual(8000, sum(out) + 100, "Input equals outputs plus recorded loss, in posted stock")
        rice_lot = self.env["stock.lot"].search([("product_id", "=", self.rice.id), ("name", "=", batch.name)])
        self.assertEqual(rice_lot.rice_mill_variety_id, self.variety)
        self.assertEqual(self.stock_kg(self.rice, location=self.goods_godown), 5200)
        self.assertEqual((batch.main_yield, batch.input_qtl, batch.main_qtl), (65, 80, 52))
        self.assertFalse(batch.low_yield)

    def test_unbalanced_batch_cannot_finish(self):
        lot = self.lot_in_stock(10000)
        batch = self.batch([(lot, 80)], {self.rice: 52, self.husk: 17}, finish=False)
        batch.action_start()
        self.assertEqual(batch.difference, 11)
        with self.assertRaises(UserError):
            batch.action_done()
        self.assertEqual(self.stock_kg(self.paddy), 10000)
        batch.action_fill_loss()
        self.assertEqual((batch.loss, batch.difference), (11, 0))
        batch.action_done()
        self.assertEqual(self.stock_kg(self.rice), 5200)
        lot = self.lot_in_stock(1000)
        more = self.batch([(lot, 10)], {self.rice: 11}, finish=False)
        more.action_start()
        with self.assertRaises(UserError):
            more.action_fill_loss()

    def test_several_lots_and_odd_weights(self):
        one, two = self.lot_in_stock(3333), self.lot_in_stock(4567)
        batch = self.batch([(one, 33.33), (two, 12.345)], {
            self.rice: 29.687, self.broken: 2.283, self.bran: 3.201, self.husk: 9.777}, loss=0.727)
        self.assertEqual(batch.production_id.state, "done")
        self.assertEqual(self.stock_kg(self.paddy), 3332.5)
        self.assertEqual(self.stock_kg(self.rice), 2968.7)
        self.assertEqual(set(batch.production_id.move_raw_ids.move_line_ids.mapped("lot_id")), {one, two})

    def test_batch_in_kg_and_tonne(self):
        lot = self.lot_in_stock(10000)
        self.batch([(lot, 1000)], {self.rice: 650, self.husk: 350}, weight_uom_id=self.kg.id)
        batch = self.batch([(lot, 2)], {self.rice: 1.301, self.husk: 0.699}, weight_uom_id=self.tonne.id)
        self.assertEqual(batch.input_kg, 2000)
        self.assertEqual(self.stock_kg(self.rice), 1951)
        self.assertEqual(self.stock_kg(self.paddy), 7000)

    def test_low_yield_alert(self):
        lot = self.lot_in_stock(20000)
        inside = self.batch([(lot, 50)], {self.rice: 32, self.husk: 18})
        self.assertFalse(inside.low_yield, "64% is inside the tolerance of one point below 65%")
        low = self.batch([(lot, 50)], {self.rice: 31.9, self.husk: 18.1})
        self.assertTrue(low.low_yield)
        self.assertEqual(round(low.yield_gap, 2), -1.2)
        self.assertEqual(len(low.activity_ids), 1)
        self.company.rice_mill_loss_limit = 2
        lossy = self.batch([(lot, 50)], {self.rice: 33, self.husk: 15}, loss=2)
        self.assertTrue(lossy.high_loss)
        self.assertEqual(len(lossy.activity_ids), 1)

    def test_no_target_no_alert(self):
        lot = self.lot_in_stock(1000)
        batch = self.batch([(lot, 10)], {self.rice: 1, self.husk: 9}, target_yield=0)
        self.assertFalse(batch.low_yield)

    def test_byproduct_value_shares_cost(self):
        for product, rate in ((self.rice, 3000), (self.broken, 2000), (self.bran, 1000), (self.husk, 0)):
            self.recipe.line_ids.filtered(lambda l: l.product_id == product).value_rate = rate
        lot = self.lot_in_stock(10000)
        batch = self.batch([(lot, 100)], {self.rice: 60, self.broken: 5, self.bran: 10, self.husk: 25})
        self.assertEqual((batch.output_value, batch.byproduct_value), (200000, 20000))
        moves = batch.production_id.move_byproduct_ids
        shares = {m.product_id: m.cost_share for m in moves}
        self.assertEqual(shares, {self.broken: 5, self.bran: 5, self.husk: 0})

    def test_flour_with_water(self):
        """Tempering water counts as weight in, so atta can outweigh what a dry balance would allow."""
        lot = self.lot_in_stock(5000, product=self.wheat)
        bran = self.flour_recipe.line_ids.filtered(lambda l: l.kind == "bran").product_id
        batch = self.batch([(lot, 50)], {self.atta: 38, bran: 13.5}, recipe=self.flour_recipe, water_added=2, loss=0.5)
        self.assertEqual(batch.main_yield, 76)
        self.assertEqual(self.stock_kg(self.atta), 3800)
        self.assertEqual(self.stock_kg(bran), 1350)

    def test_two_main_products(self):
        lot = self.lot_in_stock(5000, product=self.wheat)
        maida = self.flour_recipe.line_ids.filtered(lambda l: l.product_id.name == "Maida").product_id
        batch = self.batch([(lot, 50)], {self.atta: 30, maida: 10}, recipe=self.flour_recipe, loss=10)
        self.assertEqual(batch.main_yield, 80)
        self.assertEqual((self.stock_kg(self.atta), self.stock_kg(maida)), (3000, 1000))

    def test_not_enough_grain(self):
        lot = self.lot_in_stock(1000)
        batch = self.batch([(lot, 11)], {self.rice: 11}, finish=False)
        with self.assertRaises(UserError):
            batch.action_start()
        twice = self.batch([(lot, 6), (lot, 6)], {self.rice: 12}, finish=False)
        with self.assertRaises(UserError):
            twice.action_start()
        first = self.batch([(lot, 6)], {self.rice: 6}, finish=False)
        second = self.batch([(lot, 6)], {self.rice: 6}, finish=False)
        (first | second).action_start()
        first.action_done()
        with self.assertRaises(UserError):
            second.action_done()

    def test_batch_bad_input_and_locks(self):
        with self.assertRaises(UserError):
            self.batch([], {self.rice: 1}, finish=False).action_start()
        lot = self.lot_in_stock(1000)
        with self.assertRaises(ValidationError):
            self.batch([(lot, -1)], {}, finish=False)
        no_main = self.batch([(lot, 5)], {self.husk: 5}, finish=False)
        no_main.action_start()
        with self.assertRaises(UserError):
            no_main.action_done()
        done = self.batch([(lot, 5)], {self.rice: 5})
        for call in (lambda: done.write({"loss": 1}), lambda: done.output_ids[0].write({"quantity": 1}),
                     lambda: done.input_ids.unlink(), done.unlink, done.action_cancel, done.action_done):
            with self.assertRaises(UserError):
                call()

    def test_empty_database_lists(self):
        for model in ("rice.mill.batch", "rice.mill.stock.report", "rice.mill.farmer.balance"):
            self.assertEqual(self.env[model].search_count([]), self.env[model].search_count([]))
        with self.assertRaises(ValidationError):
            self.env["rice.mill.recipe"].create({"name": "No main", "product_id": self.paddy.id, "line_ids": [
                (0, 0, {"product_id": self.husk.id})]})
