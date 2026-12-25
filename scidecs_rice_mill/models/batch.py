# -*- coding: utf-8 -*-
"""Milling batch: grain lots in, rice or flour and by-products out, and a weight balance that must close."""
import logging

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_is_zero, float_round

from .compat import AVERAGE, MOVE_UOM, MO_LOT, MO_UOM, NO_TOTAL, sql_constraints, uom_step
from .mill_mixin import KG_PER_QUINTAL, WEIGHT_DIGITS
from .recipe import OUTPUT_KINDS

_logger = logging.getLogger(__name__)


class RiceMillBatch(models.Model):
    _name = "rice.mill.batch"
    _description = "Milling Batch"
    _inherit = ["mail.thread", "mail.activity.mixin", "rice.mill.mixin"]
    _order = "date desc, id desc"
    _check_company_auto = True

    name = fields.Char("Batch No.", required=True, readonly=True, copy=False, default=lambda self: self.env._("New"))
    state = fields.Selection([
        ("draft", "Planned"), ("progress", "Milling"), ("done", "Done"), ("cancel", "Cancelled")], "Status",
        default="draft", required=True, tracking=True, copy=False, index=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    date = fields.Date("Milling Date", required=True, default=fields.Date.context_today)
    shift = fields.Char()
    user_id = fields.Many2one("res.users", "Supervisor", default=lambda self: self.env.user, tracking=True)
    recipe_id = fields.Many2one("rice.mill.recipe", required=True, check_company=True,
                                domain="[('company_id', '=', company_id)]")
    grain_id = fields.Many2one(related="recipe_id.product_id", string="Grain", store=True)
    variety_id = fields.Many2one("rice.mill.variety", compute="_compute_variety", store=True, readonly=False)
    season_id = fields.Many2one("rice.mill.season", check_company=True,
                                default=lambda self: self.env["rice.mill.mixin"]._default_season())
    contract_id = fields.Many2one("rice.mill.contract", "Job / CMR Order", check_company=True, index=True,
                                  domain="[('state', '=', 'open'), ('company_id', '=', company_id)]",
                                  help="Set this when the grain belongs to a customer or agency.")
    contract_type = fields.Selection(related="contract_id.type")
    owner_id = fields.Many2one(related="contract_id.partner_id", string="Grain Owner", store=True)
    weight_uom_id = fields.Many2one(
        "uom.uom", "Unit", required=True,
        default=lambda self: self.env.company.rice_mill_batch_uom_id or self.env.ref(
            "scidecs_rice_mill.uom_quintal"),
        domain=lambda self: [("id", "in", self.env["rice.mill.mixin"]._weight_uoms().ids)])
    input_ids = fields.One2many("rice.mill.batch.input", "batch_id", "Grain Lines", copy=False)
    output_ids = fields.One2many("rice.mill.batch.output", "batch_id", "Outputs", copy=False,
                                 compute="_compute_output_ids", store=True, readonly=False)
    water_added = fields.Float(digits=WEIGHT_DIGITS, copy=False,
                               help="Water added while tempering wheat or soaking paddy. It counts as weight in.")
    loss = fields.Float("Recorded Loss", digits=WEIGHT_DIGITS, copy=False, tracking=True,
                        help="Dust, stones, evaporation and anything else that did not become stock.")

    input_weight = fields.Float("Grain In", digits=WEIGHT_DIGITS, compute="_compute_balance", store=True)
    output_weight = fields.Float("Total Output", digits=WEIGHT_DIGITS, compute="_compute_balance", store=True)
    difference = fields.Float("Unexplained Difference", digits=WEIGHT_DIGITS, compute="_compute_balance", store=True,
                              help="Grain and water in, less outputs and recorded loss. It must be zero to finish.")
    input_kg = fields.Float("Grain In (kg)", digits=(16, 2), compute="_compute_balance", store=True)
    input_qtl = fields.Float("Grain In (qtl)", digits=WEIGHT_DIGITS, compute="_compute_balance", store=True)
    main_qtl = fields.Float("Main Product (qtl)", digits=WEIGHT_DIGITS, compute="_compute_balance", store=True)
    byproduct_qtl = fields.Float("By-products (qtl)", digits=WEIGHT_DIGITS, compute="_compute_balance", store=True)
    loss_qtl = fields.Float("Loss (qtl)", digits=WEIGHT_DIGITS, compute="_compute_balance", store=True)
    loss_percent = fields.Float("Loss %", digits=(16, 2), compute="_compute_balance", store=True, **AVERAGE)
    main_yield = fields.Float("Main Yield %", digits=(16, 2), compute="_compute_balance", store=True, **AVERAGE)
    target_yield = fields.Float("Target Yield %", digits=(16, 2), compute="_compute_target", store=True,
                                readonly=False, **AVERAGE)
    tolerance = fields.Float("Tolerance (points)", digits=(16, 2), compute="_compute_target", store=True,
                             readonly=False, **AVERAGE)
    yield_gap = fields.Float("Yield vs Target", digits=(16, 2), compute="_compute_balance", store=True,
                             **AVERAGE, help="Points above (+) or below (-) the target.")
    low_yield = fields.Boolean("Yield Below Tolerance", compute="_compute_balance", store=True)
    high_loss = fields.Boolean("Loss Above Limit", compute="_compute_balance", store=True)
    byproduct_value = fields.Monetary(compute="_compute_balance", store=True)
    output_value = fields.Monetary("Total Output Value", compute="_compute_balance", store=True)
    production_id = fields.Many2one("mrp.production", "Manufacturing Order", readonly=True, copy=False)
    invoice_id = fields.Many2one("account.move", "Milling Invoice", readonly=True, copy=False)
    note = fields.Text()

    # --------------------------------------------------------------- computes
    @api.depends("recipe_id")
    def _compute_variety(self):
        for batch in self:
            batch.variety_id = batch.recipe_id.variety_id or batch.variety_id

    @api.depends("recipe_id")
    def _compute_target(self):
        for batch in self:
            batch.target_yield = batch.recipe_id.main_target
            batch.tolerance = batch.recipe_id.tolerance

    @api.depends("recipe_id")
    def _compute_output_ids(self):
        for batch in self:
            if batch.state != "draft" or not batch.recipe_id:
                continue
            stock = batch._default_location()
            batch.output_ids = [(5, 0, 0)] + [(0, 0, {
                "product_id": line.product_id.id, "kind": line.kind, "target_percent": line.target_percent,
                "value_rate": line.value_rate, "location_id": (line.location_id or stock).id,
            }) for line in batch.recipe_id.line_ids]

    def _default_location(self):
        company = self.company_id or self.env.company
        return self.env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1).lot_stock_id

    @api.depends("input_ids.quantity", "output_ids.quantity", "output_ids.kind", "output_ids.value_rate",
                 "water_added", "loss", "weight_uom_id", "target_yield", "tolerance", "company_id.rice_mill_loss_limit")
    def _compute_balance(self):
        for batch in self:
            uom = batch.weight_uom_id
            grain = sum(batch.input_ids.mapped("quantity"))
            outputs = sum(batch.output_ids.mapped("quantity"))
            main = sum(batch.output_ids.filtered(lambda o: o.kind == "main").mapped("quantity"))
            batch.input_weight = grain
            batch.output_weight = outputs
            batch.difference = float_round(grain + batch.water_added - outputs - batch.loss, precision_digits=3)
            batch.input_kg = self._to_kg(grain, uom)
            batch.input_qtl = batch.input_kg / KG_PER_QUINTAL
            batch.main_qtl = self._to_kg(main, uom) / KG_PER_QUINTAL
            batch.byproduct_qtl = self._to_kg(outputs - main, uom) / KG_PER_QUINTAL
            batch.loss_qtl = self._to_kg(batch.loss, uom) / KG_PER_QUINTAL
            batch.loss_percent = batch.loss / grain * 100 if grain else 0
            batch.main_yield = main / grain * 100 if grain else 0
            measured = bool(grain and main)
            batch.yield_gap = batch.main_yield - batch.target_yield if measured and batch.target_yield else 0
            batch.low_yield = bool(measured and batch.target_yield and float_compare(
                batch.main_yield, batch.target_yield - batch.tolerance, precision_digits=2) < 0)
            limit = batch.company_id.rice_mill_loss_limit
            batch.high_loss = bool(limit and float_compare(batch.loss_percent, limit, precision_digits=2) > 0)
            batch.output_value = sum(batch.output_ids.mapped("value"))
            batch.byproduct_value = sum(batch.output_ids.filtered(lambda o: o.kind != "main").mapped("value"))

    # ------------------------------------------------------------ constraints
    @api.constrains("water_added", "loss")
    def _check_values(self):
        for batch in self:
            if min(batch.water_added, batch.loss) < 0:
                raise ValidationError(self.env._("Water and loss cannot be negative."))

    @api.constrains("contract_id", "recipe_id")
    def _check_contract(self):
        for batch in self:
            if batch.contract_id and batch.contract_id.product_id != batch.recipe_id.product_id:
                raise ValidationError(self.env._("%(order)s is for %(product)s. Choose a recipe for that grain.",
                                                 order=batch.contract_id.name,
                                                 product=batch.contract_id.product_id.display_name))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            company = vals.get("company_id") or self.env.company.id
            vals["name"] = self.env["ir.sequence"].with_company(company).next_by_code("rice.mill.batch")
        return super().create(vals_list)

    LOCKED = {"recipe_id", "contract_id", "company_id", "input_ids", "output_ids", "weight_uom_id", "water_added",
              "loss", "date", "variety_id", "target_yield", "tolerance"}

    def write(self, vals):
        if self.LOCKED & set(vals) and any(b.state in ("done", "cancel") for b in self):
            raise UserError(self.env._("A finished or cancelled batch cannot be changed."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_done(self):
        if any(b.state in ("progress", "done") for b in self):
            raise UserError(self.env._("A batch that has started cannot be deleted."))

    def _check_editable(self):
        if any(batch.state in ("done", "cancel") for batch in self):
            raise UserError(self.env._("A finished or cancelled batch cannot be changed."))

    # ---------------------------------------------------------------- actions
    def action_start(self):
        for batch in self:
            if batch.state != "draft":
                raise UserError(self.env._("%s has already started.", batch.name))
            batch._check_inputs()
            batch.state = "progress"

    def action_back(self):
        if any(b.state != "progress" for b in self):
            raise UserError(self.env._("Only a batch being milled can go back to planned."))
        self.state = "draft"

    def action_cancel(self):
        if any(b.state == "done" for b in self):
            raise UserError(self.env._("A finished batch has already moved stock and cannot be cancelled."))
        self.state = "cancel"

    def action_fill_loss(self):
        """Put whatever is unexplained into the recorded loss."""
        for batch in self:
            loss = float_round(batch.loss + batch.difference, precision_digits=3)
            if loss < 0:
                raise UserError(self.env._("The outputs weigh more than what went in. Check the weights."))
            batch.loss = loss

    def _check_inputs(self):
        self.ensure_one()
        if not self.input_ids:
            raise UserError(self.env._("Add the grain lots that go into the mill."))
        if self.contract_id and self.contract_id.state != "open":
            raise UserError(self.env._("%s is not open.", self.contract_id.name))
        needed = {}
        for line in self.input_ids:
            self._check_weight_product(line.product_id)
            if line.quantity <= 0:
                raise UserError(self.env._("Enter the weight of every grain lot."))
            if line.product_id.tracking == "lot" and not line.lot_id:
                raise UserError(self.env._("Choose the lot of %s.", line.product_id.display_name))
            key = (line.product_id, line.lot_id, line.location_id)
            needed[key] = needed.get(key, 0) + self._to_kg(line.quantity, self.weight_uom_id)
        for (product, lot, location), kg in needed.items():
            free = self._free_kg(product, location, lot, self.owner_id)
            if float_compare(free, kg, precision_digits=2) < 0:
                raise UserError(self.env._(
                    "Only %(free).2f kg of %(product)s %(lot)s is free in %(place)s, but the batch needs %(kg).2f kg.",
                    free=free, product=product.display_name, lot=lot.name or "", place=location.display_name, kg=kg))

    def action_done(self):
        for batch in self:
            if batch.state != "progress":
                raise UserError(self.env._("Start the batch before finishing it."))
            batch._check_inputs()
            outputs = batch.output_ids.filtered(lambda o: o.quantity > 0)
            if not outputs.filtered(lambda o: o.kind == "main"):
                raise UserError(self.env._("Enter the weight of the main product."))
            for output in outputs:
                self._check_weight_product(output.product_id)
                if not output.location_id:
                    raise UserError(self.env._("Choose the godown of %s.", output.product_id.display_name))
            if not float_is_zero(batch.difference, precision_digits=3):
                raise UserError(self.env._(
                    "The weights do not balance: %(diff).3f %(unit)s is unexplained. Correct a weight or record it "
                    "as loss.", diff=batch.difference, unit=batch.weight_uom_id.name))
            batch._split_ownership(outputs)
            batch.production_id = batch._produce(outputs)
            batch.state = "done"
            batch._alert()

    def _split_ownership(self, outputs):
        """How much of each output belongs to the customer. The rest is the mill's own stock."""
        self.ensure_one()
        contract = self.contract_id
        if not contract:
            return
        share = contract._customer_share_kg(self.input_kg) if contract.type == "cmr" else None
        for output in outputs.sorted(lambda o: (o.kind != "main", o.sequence, o.id)):
            kg = output.quantity_kg
            if output.kind == "main":
                if share is not None:
                    kg = min(kg, share)
                    share = float_round(share - kg, precision_digits=2)
                output.customer_kg = kg
            else:
                output.customer_kg = kg if contract.byproducts_to == "customer" and contract.type == "job" else 0

    def _produce(self, outputs):
        """One manufacturing order: the grain lots in, the first main product as its product, the rest as by-products."""
        self.ensure_one()
        main = outputs.filtered(lambda o: o.kind == "main")[0]
        others = outputs - main
        warehouse = self._warehouse(self.company_id, self.input_ids[:1].location_id)
        kg = self._uom_kg()
        production_location = self.env["stock.location"].search([
            ("usage", "=", "production"), ("company_id", "=", self.company_id.id)], limit=1)
        if not production_location:
            raise UserError(self.env._("%s has no production location.", self.company_id.display_name))
        value = sum(outputs.mapped("value"))

        def move(product, qty, source, dest, **extra):
            vals = {"product_id": product.id, "product_uom_qty": qty, MOVE_UOM: kg.id, "location_id": source.id,
                    "location_dest_id": dest.id, "company_id": self.company_id.id, "origin": self.name,
                    "picking_type_id": warehouse.manu_type_id.id, "warehouse_id": warehouse.id, **extra}
            if "name" in self.env["stock.move"]._fields:
                vals["name"] = self.name
            return (0, 0, vals)

        source = self.input_ids[:1].location_id
        inputs = {}
        for line in self.input_ids:
            inputs.setdefault(line.product_id, []).append(line)
        order = self.env["mrp.production"].with_company(self.company_id).create({
            "product_id": main.product_id.id, "product_qty": main.quantity_kg, MO_UOM: kg.id, "bom_id": False,
            "picking_type_id": warehouse.manu_type_id.id, "company_id": self.company_id.id, "origin": self.name,
            "location_src_id": source.id, "location_dest_id": main.location_id.id,
            "move_raw_ids": [move(product, sum(self._line_kg(l) for l in lines), lines[0].location_id,
                                  production_location) for product, lines in inputs.items()],
        })
        # Odoo adds the main product's move lazily: read it first, or writing the by-products cancels it.
        if order.move_finished_ids.product_id != main.product_id:
            raise UserError(self.env._("Odoo did not prepare %s for production.", main.product_id.display_name))
        order.write({"move_byproduct_ids": [
            move(o.product_id, o.quantity_kg, production_location, o.location_id,
                 cost_share=float_round(o.value / value * 100, precision_digits=2) if value else 0)
            for o in others]})
        order.action_confirm()
        lots = {o: self._get_lot(o.product_id, self.name, self.company_id, self.variety_id, self.season_id)
                for o in outputs}
        if lots[main]:
            order[MO_LOT] = lots[main]
        order.qty_producing = main.quantity_kg
        order.set_qty_producing()
        for product, lines in inputs.items():
            raw = order.move_raw_ids.filtered(lambda m: m.product_id == product)
            self._set_move_lines(raw, [
                (l.location_id, l.lot_id, self.owner_id, self._line_kg(l)) for l in lines])
        for output in outputs:
            finished = order.move_finished_ids.filtered(lambda m: m.product_id == output.product_id)
            own = float_round(output.quantity_kg - output.customer_kg, precision_digits=2)
            split = [(self.owner_id, output.customer_kg), (None, own)]
            self._set_move_lines(finished, [
                (finished.location_id, lots[output], owner, qty) for owner, qty in split if qty > 0],
                output.location_id)
            if output == main:
                # Odoo counts a picked main move as already produced and would post nothing; it picks it itself.
                finished.picked = False
        order.with_context(skip_consumption=True, skip_backorder=True, skip_redirection=True).button_mark_done()
        if order.state != "done":
            raise UserError(self.env._("Odoo could not complete the manufacturing order %s.", order.name))
        self._check_posted(order, outputs)
        return order

    def _line_kg(self, line):
        return float_round(self._to_kg(line.quantity, self.weight_uom_id), precision_digits=2)

    def _check_posted(self, order, outputs):
        """The stock Odoo posted must be exactly what the batch says, lot by lot and owner by owner."""
        def posted(moves):
            totals = {}
            for line in moves.move_line_ids:
                key = (line.product_id.id, line.owner_id.id)
                totals[key] = totals.get(key, 0) + self._to_kg(line.quantity_product_uom, line.product_id.uom_id)
            return totals

        expected_in, expected_out = {}, {}
        for line in self.input_ids:
            key = (line.product_id.id, self.owner_id.id)
            expected_in[key] = expected_in.get(key, 0) + self._line_kg(line)
        for output in outputs:
            for owner, qty in ((self.owner_id.id, output.customer_kg),
                               (False, output.quantity_kg - output.customer_kg)):
                if float_compare(qty, 0, precision_digits=2) > 0:
                    key = (output.product_id.id, owner)
                    expected_out[key] = expected_out.get(key, 0) + qty
        for moves, expected in ((order.move_raw_ids, expected_in), (order.move_finished_ids, expected_out)):
            real = posted(moves.filtered(lambda m: m.state == "done"))
            if set(real) != set(expected) or any(
                    abs(real[key] - qty) > self._stock_step(key[0]) for key, qty in expected.items()):
                _logger.warning("%s: expected (product, owner): kg %s, Odoo has %s", self.name, expected, real)
                raise UserError(self.env._(
                    "The stock Odoo would post for %s differs from the batch weights, so nothing was saved. "
                    "Keep mill products in kg with two decimals.", self.name))

    def _stock_step(self, product_id):
        """Smallest weight the product's own unit can hold, in kg."""
        product = self.env["product.product"].browse(product_id)
        return max(0.01, self._to_kg(uom_step(self.env, product.uom_id), product.uom_id)) + 0.001

    def _alert(self):
        self.ensure_one()
        messages = []
        if self.low_yield:
            messages.append(self.env._(
                "Main yield %(real).2f%% is below the target of %(target).2f%% by more than %(tolerance).2f points.",
                real=self.main_yield, target=self.target_yield, tolerance=self.tolerance))
        if self.high_loss:
            messages.append(self.env._("Loss of %(loss).2f%% is above the limit of %(limit).2f%%.",
                                       loss=self.loss_percent, limit=self.company_id.rice_mill_loss_limit))
        if messages:
            self.activity_schedule("mail.mail_activity_data_todo", user_id=(self.user_id or self.env.user).id,
                                   summary=self.env._("Check the yield of %s", self.name), note=" ".join(messages))

    def action_view_production(self):
        return self._open(self.production_id, self.env._("Manufacturing Order"))


class RiceMillBatchInput(models.Model):
    _name = "rice.mill.batch.input"
    _description = "Milling Batch Grain"
    _inherit = ["rice.mill.mixin"]
    _check_company_auto = True

    batch_id = fields.Many2one("rice.mill.batch", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="batch_id.company_id", store=True)
    product_id = fields.Many2one(related="batch_id.grain_id", store=True)
    lot_id = fields.Many2one("stock.lot", "Lot", check_company=True,
                             domain="[('product_id', '=', product_id), ('product_qty', '>', 0)]")
    variety_id = fields.Many2one(related="lot_id.rice_mill_variety_id")
    location_id = fields.Many2one("stock.location", "Godown", required=True, check_company=True, precompute=True,
                                  compute="_compute_location", store=True, readonly=False,
                                  domain="[('usage', '=', 'internal')]")
    available = fields.Float("Free Stock", digits=WEIGHT_DIGITS, compute="_compute_available",
                             help="Unreserved stock of the grain's owner in this godown.")
    quantity = fields.Float("Weight", digits=WEIGHT_DIGITS)

    @api.depends("lot_id")
    def _compute_location(self):
        for line in self:
            quant = line.lot_id.quant_ids.filtered(
                lambda q: q.location_id.usage == "internal" and q.quantity > 0
                and q.owner_id == line.batch_id.owner_id)[:1]
            line.location_id = quant.location_id or line.location_id or line.batch_id._default_location()

    @api.depends("lot_id", "location_id", "product_id", "batch_id.owner_id", "batch_id.weight_uom_id", "batch_id.state")
    def _compute_available(self):
        for line in self:
            free = 0
            if line.product_id and line.location_id and (line.lot_id or line.product_id.tracking != "lot"):
                free = self._free_kg(line.product_id, line.location_id._origin, line.lot_id._origin,
                                     line.batch_id.owner_id._origin)
            line.available = self._from_kg(free, line.batch_id.weight_uom_id)

    @api.constrains("quantity")
    def _check_quantity(self):
        if any(line.quantity < 0 for line in self):
            raise ValidationError(self.env._("A weight cannot be negative."))

    def write(self, vals):
        self.batch_id._check_editable()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_if_open(self):
        self.batch_id._check_editable()


class RiceMillBatchOutput(models.Model):
    _name = "rice.mill.batch.output"
    _description = "Milling Batch Output"
    _inherit = ["rice.mill.mixin"]
    _order = "batch_id desc, sequence, id"
    _check_company_auto = True

    batch_id = fields.Many2one("rice.mill.batch", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="batch_id.company_id", store=True)
    currency_id = fields.Many2one(related="batch_id.currency_id")
    state = fields.Selection(string="Status", related="batch_id.state", store=True)
    date = fields.Date(related="batch_id.date", store=True)
    variety_id = fields.Many2one(related="batch_id.variety_id", store=True)
    season_id = fields.Many2one(related="batch_id.season_id", store=True)
    contract_id = fields.Many2one(related="batch_id.contract_id", store=True)
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one("product.product", "Output", required=True, check_company=True,
                                 domain=[("rice_mill_type", "not in", (False, "grain"))])
    kind = fields.Selection(OUTPUT_KINDS, "Type", required=True, compute="_compute_kind", store=True, readonly=False,
                            precompute=True)
    location_id = fields.Many2one("stock.location", "Godown", domain="[('usage', '=', 'internal')]",
                                  check_company=True)
    quantity = fields.Float("Weight", digits=WEIGHT_DIGITS, **NO_TOTAL)
    quantity_kg = fields.Float("Weight (kg)", digits=(16, 2), compute="_compute_quantities", store=True)
    quantity_qtl = fields.Float("Weight (qtl)", digits=WEIGHT_DIGITS, compute="_compute_quantities", store=True)
    target_percent = fields.Float("Target %", digits=(16, 2), **AVERAGE)
    yield_percent = fields.Float("Yield %", digits=(16, 2), compute="_compute_quantities", store=True,
                                 **AVERAGE)
    value_rate = fields.Monetary("Value per Quintal", **AVERAGE)
    value = fields.Monetary(compute="_compute_quantities", store=True)
    customer_kg = fields.Float("Belongs to Customer (kg)", digits=(16, 2), readonly=True, copy=False)

    sql_constraints(locals(), ("product_uniq", "unique(batch_id, product_id)",
                               "Each output can be on the batch only once."))

    @api.depends("product_id")
    def _compute_kind(self):
        for line in self:
            kind = line.product_id.rice_mill_type
            line.kind = kind if kind and kind != "grain" else line.kind or "other"

    @api.depends("quantity", "value_rate", "batch_id.weight_uom_id", "batch_id.input_ids.quantity")
    def _compute_quantities(self):
        for line in self:
            batch = line.batch_id
            grain = sum(batch.input_ids.mapped("quantity"))
            line.quantity_kg = float_round(self._to_kg(line.quantity, batch.weight_uom_id), precision_digits=2)
            line.quantity_qtl = line.quantity_kg / KG_PER_QUINTAL
            line.yield_percent = line.quantity / grain * 100 if grain else 0
            line.value = line.quantity_qtl * line.value_rate

    @api.constrains("quantity", "value_rate")
    def _check_quantity(self):
        if any(line.quantity < 0 or line.value_rate < 0 for line in self):
            raise ValidationError(self.env._("A weight or value cannot be negative."))

    def write(self, vals):
        if set(vals) - {"customer_kg"}:
            self.batch_id._check_editable()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_if_open(self):
        self.batch_id._check_editable()
