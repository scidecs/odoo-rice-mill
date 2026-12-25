# -*- coding: utf-8 -*-
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import MillCommon


@tagged("post_install", "-at_install")
class TestSetup(MillCommon):

    def test_units(self):
        mixin = self.env["rice.mill.mixin"]
        self.assertEqual(mixin._to_kg(1.5, self.quintal), 150)
        self.assertEqual(mixin._to_kg(1.5, self.tonne), 1500)
        self.assertEqual(mixin._from_kg(12345, self.quintal), 123.45)
        self.assertEqual(mixin._from_kg(12345, self.tonne), 12.345)

    def test_wizard_can_run_twice(self):
        def counts():
            return [self.env[m].search_count([]) for m in (
                "product.product", "rice.mill.recipe", "rice.mill.season", "stock.location", "rice.mill.bag.type")]
        before = counts()
        self.env["rice.mill.setup.wizard"].create({"rice": True, "flour": True}).action_apply()
        self.assertEqual(counts(), before)
        self.env["rice.mill.setup"]._install()
        self.assertEqual(self.env["uom.uom"].search_count([("name", "=", "Quintal")]), 1)

    def test_no_built_in_rates(self):
        """A new season and new quality rules carry no figure of ours."""
        season = self.env["rice.mill.season"].create(
            {"name": "Later", "date_start": "2050-01-01", "date_end": "2050-12-31"})
        self.assertFalse(any([season.market_fee_percent, season.commission_rate, season.outturn_raw,
                              season.outturn_parboiled, season.rate_ids]))
        foreign = self.env.ref("scidecs_rice_mill.quality_foreign")
        self.assertEqual((foreign.method, foreign.limit), ("none", 0))

    def test_season_checks(self):
        Season = self.env["rice.mill.season"]
        with self.assertRaises(ValidationError):
            Season.create({"name": "Overlap", "date_start": self.season.date_start, "date_end": self.season.date_end})
        with self.assertRaises(ValidationError):
            Season.create({"name": "Backwards", "date_start": "2051-02-01", "date_end": "2051-01-01"})
        with self.assertRaises(ValidationError):
            self.season.outturn_raw = 101

    def test_mill_product_needs_weight_unit(self):
        with self.assertRaises(ValidationError):
            self.env["product.template"].create({
                "name": "Rice by piece", "rice_mill_type": "main", "uom_id": self.env.ref("uom.product_uom_unit").id})
