# -*- coding: utf-8 -*-
"""Gate entry, weighbridge slip and grain quality check in one document."""
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_round

from .compat import MOVE_UOM
from .mill_mixin import WEIGHT_DIGITS

IN_PURPOSES = ("purchase", "job_in")


class RiceMillGate(models.Model):
    _name = "rice.mill.gate"
    _description = "Gate & Weighbridge Slip"
    _inherit = ["mail.thread", "mail.activity.mixin", "rice.mill.mixin"]
    _order = "date desc, id desc"
    _check_company_auto = True

    name = fields.Char("Slip No.", required=True, readonly=True, copy=False, default=lambda self: self.env._("New"))
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    purpose = fields.Selection([
        ("purchase", "Grain purchase (in)"),
        ("job_in", "Customer or CMR grain (in)"),
        ("sale", "Sale dispatch (out)"),
        ("job_out", "Customer or CMR rice (out)"),
    ], required=True, default="purchase", tracking=True)
    direction = fields.Selection([("in", "In"), ("out", "Out")], compute="_compute_direction", store=True)
    state = fields.Selection([
        ("draft", "At Gate"),
        ("weighed", "Weighed"),
        ("accepted", "Accepted"),
        ("done", "Done"),
        ("rejected", "Rejected"),
        ("cancel", "Cancelled"),
    ], "Status", default="draft", required=True, tracking=True, copy=False, index=True)
    date = fields.Datetime("Arrived", required=True, default=fields.Datetime.now, copy=False)
    date_done = fields.Datetime("Completed", readonly=True, copy=False)
    partner_id = fields.Many2one("res.partner", "Party", tracking=True, check_company=True)
    agent_id = fields.Many2one("res.partner", "Agent", compute="_compute_agent", store=True, readonly=False,
                               domain=[("is_rice_mill_agent", "=", True)], check_company=True)
    contract_id = fields.Many2one("rice.mill.contract", "Job / CMR Order", check_company=True, index=True,
                                  domain="[('state', '=', 'open'), ('company_id', '=', company_id)]")
    picking_id = fields.Many2one("stock.picking", "Delivery Order", check_company=True, copy=False,
                                 domain="[('picking_type_code', '=', 'outgoing'), ('company_id', '=', company_id), "
                                        "('state', 'in', ('confirmed', 'assigned'))]")
    transfer_id = fields.Many2one("stock.picking", "Transfer", readonly=True, copy=False)
    product_id = fields.Many2one("product.product", "Product", tracking=True, check_company=True,
                                 domain=[("rice_mill_type", "!=", False)])
    variety_id = fields.Many2one("rice.mill.variety")
    location_id = fields.Many2one("stock.location", "Godown", check_company=True,
                                  compute="_compute_location", store=True, readonly=False, precompute=True,
                                  domain="[('usage', '=', 'internal'), ('company_id', '=', company_id)]")
    lot_id = fields.Many2one("stock.lot", "Only Lot", domain="[('product_id', '=', product_id)]", check_company=True,
                             help="Leave empty to take the oldest lots first.")
    vehicle_no = fields.Char("Vehicle No.")
    driver_name = fields.Char("Driver")
    reference = fields.Char("Weighbridge / Challan No.")

    weight_uom_id = fields.Many2one(
        "uom.uom", "Unit", required=True,
        default=lambda self: self.env.company.rice_mill_gate_uom_id or self.env.ref("uom.product_uom_kgm"),
        domain=lambda self: [("id", "in", self.env["rice.mill.mixin"]._weight_uoms().ids)])
    gross_weight = fields.Float("Gross (loaded)", digits=WEIGHT_DIGITS, tracking=True, copy=False)
    tare_weight = fields.Float("Tare (empty)", digits=WEIGHT_DIGITS, tracking=True, copy=False)
    bag_type_id = fields.Many2one("rice.mill.bag.type", "Bag Type")
    bag_count = fields.Integer("Bags", copy=False)
    bag_unit_kg = fields.Float("Empty Bag (kg)", digits=(16, 3), compute="_compute_bag_unit", store=True,
                               readonly=False)
    bag_weight = fields.Float("Bags' Own Weight", digits=WEIGHT_DIGITS, compute="_compute_net", store=True)
    net_weight = fields.Float("Net Weight", digits=WEIGHT_DIGITS, compute="_compute_net", store=True)
    net_kg = fields.Float("Net (kg)", digits=(16, 2), compute="_compute_net", store=True)

    quality_line_ids = fields.One2many("rice.mill.quality.line", "gate_id", "Quality Check", copy=False,
                                       default=lambda self: self._default_quality_lines())
    weight_deduction_percent = fields.Float("Weight Deduction %", digits=(16, 3), compute="_compute_deduction",
                                            store=True)
    price_deduction_percent = fields.Float("Price Deduction %", digits=(16, 3), compute="_compute_deduction",
                                           store=True)
    price_deduction_amount = fields.Float("Price Deduction per Quintal", digits=(16, 2),
                                          compute="_compute_deduction", store=True)
    payable_kg = fields.Float("Payable (kg)", digits=(16, 2), compute="_compute_deduction", store=True)
    beyond_reject = fields.Boolean(compute="_compute_deduction", store=True)

    ordered_kg = fields.Float("Ordered (kg)", digits=(16, 2), compute="_compute_ordered")
    keep_backorder = fields.Boolean("Deliver the Rest Later",
                                    help="Keep a back order when the vehicle carries less than was ordered.")
    slip_line_ids = fields.One2many("rice.mill.purchase.line", "gate_id", groups="scidecs_rice_mill.group_mill_user")
    slip_id = fields.Many2one("rice.mill.purchase", "Purchase Slip", compute="_compute_slip",
                              groups="scidecs_rice_mill.group_mill_user")
    bag_move_ids = fields.One2many("rice.mill.bag.move", "gate_id")
    note = fields.Text()

    # --------------------------------------------------------------- defaults
    @api.model
    def _quality_values(self, product=None, company=None):
        company = company or self.env.company
        parameters = self.env["rice.mill.quality.parameter"].search([("company_id", "in", (False, company.id))])
        return [(0, 0, {"parameter_id": p.id}) for p in parameters
                if not p.product_ids or (product and product in p.product_ids)]

    @api.model
    def _default_quality_lines(self):
        if self.env.context.get("default_purpose", "purchase") not in IN_PURPOSES:
            return []
        product = self.env["product.product"].browse(self.env.context.get("default_product_id") or [])
        return self._quality_values(product)

    @api.onchange("product_id", "purpose")
    def _onchange_quality(self):
        if self.state == "draft" and not any(self.quality_line_ids.mapped("value")):
            values = []
            if self.purpose in IN_PURPOSES:
                values = self._quality_values(self.product_id._origin, self.company_id)
            self.quality_line_ids = [(5, 0, 0)] + values

    @api.onchange("contract_id")
    def _onchange_contract(self):
        if self.contract_id:
            self.partner_id = self.contract_id.partner_id
            self.variety_id = self.contract_id.variety_id
            if self.purpose == "job_in":
                self.product_id = self.contract_id.product_id

    @api.onchange("picking_id")
    def _onchange_picking(self):
        if self.picking_id:
            self.partner_id = self.picking_id.partner_id
            moves = self._open_moves()
            self.product_id = moves.product_id if len(moves) == 1 else False
            self.location_id = self.picking_id.location_id

    # --------------------------------------------------------------- computes
    @api.depends("purpose")
    def _compute_direction(self):
        for gate in self:
            gate.direction = "in" if gate.purpose in IN_PURPOSES else "out"

    @api.depends("partner_id")
    def _compute_agent(self):
        for gate in self:
            if gate.partner_id.rice_mill_agent_id and not gate.agent_id:
                gate.agent_id = gate.partner_id.rice_mill_agent_id

    @api.depends("company_id")
    def _compute_location(self):
        for gate in self:
            if gate.location_id.company_id != gate.company_id:
                gate.location_id = self.env["stock.warehouse"].search(
                    [("company_id", "=", gate.company_id.id)], limit=1).lot_stock_id

    @api.depends("bag_type_id")
    def _compute_bag_unit(self):
        for gate in self:
            gate.bag_unit_kg = gate.bag_type_id.empty_weight

    @api.depends("gross_weight", "tare_weight", "bag_count", "bag_unit_kg", "weight_uom_id")
    def _compute_net(self):
        for gate in self:
            bags = gate.bag_count * gate.bag_unit_kg
            net = 0.0
            if gate.gross_weight and gate.gross_weight > gate.tare_weight:
                net = gate._to_kg(gate.gross_weight - gate.tare_weight, gate.weight_uom_id) - bags
            # Weighbridges read whole kilograms; the bags' own weight is rounded with the net.
            gate.net_kg = max(0.0, float_round(net, precision_digits=0))
            gate.net_weight = gate._from_kg(gate.net_kg, gate.weight_uom_id)
            gate.bag_weight = gate._from_kg(bags, gate.weight_uom_id)

    @api.depends("net_kg", "quality_line_ids.deduction", "quality_line_ids.method", "quality_line_ids.beyond_reject")
    def _compute_deduction(self):
        for gate in self:
            totals = dict.fromkeys(("weight", "price_percent", "price_amount", "none"), 0.0)
            for line in gate.quality_line_ids:
                totals[line.method or "none"] += line.deduction
            gate.weight_deduction_percent = min(100.0, totals["weight"])
            gate.price_deduction_percent = min(100.0, totals["price_percent"])
            gate.price_deduction_amount = totals["price_amount"]
            gate.payable_kg = float_round(
                gate.net_kg * (1 - gate.weight_deduction_percent / 100), precision_digits=0)
            gate.beyond_reject = any(gate.quality_line_ids.mapped("beyond_reject"))

    def _open_moves(self):
        return self.picking_id.move_ids.filtered(lambda m: m.state not in ("done", "cancel"))

    @api.depends("picking_id.move_ids.product_uom_qty", "picking_id.move_ids.state")
    def _compute_ordered(self):
        for gate in self:
            gate.ordered_kg = sum(
                gate._to_kg(m.product_uom_qty, m[MOVE_UOM]) for m in gate.picking_id.move_ids
                if m.state != "cancel" and m.product_id.rice_mill_type)

    @api.depends("slip_line_ids.slip_id.state")
    def _compute_slip(self):
        for gate in self:
            gate.slip_id = gate.slip_line_ids.filtered(lambda l: l.slip_id.state != "cancel")[:1].slip_id

    # ------------------------------------------------------------ constraints
    @api.constrains("gross_weight", "tare_weight", "bag_count", "bag_unit_kg")
    def _check_weights(self):
        for gate in self:
            if min(gate.gross_weight, gate.tare_weight, gate.bag_count, gate.bag_unit_kg) < 0:
                raise ValidationError(self.env._("Weights and bag counts cannot be negative."))

    @api.constrains("contract_id", "partner_id", "purpose")
    def _check_contract(self):
        for gate in self:
            if gate.contract_id and gate.purpose in ("job_in", "job_out") and (
                    gate.partner_id != gate.contract_id.partner_id):
                raise ValidationError(self.env._("The party must be the customer of the job or CMR order."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            company = vals.get("company_id") or self.env.company.id
            vals["name"] = self.env["ir.sequence"].with_company(company).next_by_code("rice.mill.gate")
        gates = super().create(vals_list)
        gates.filtered(lambda g: g.direction == "out").quality_line_ids.unlink()
        return gates

    LOCKED = {"purpose", "partner_id", "contract_id", "picking_id", "product_id", "variety_id", "location_id",
              "weight_uom_id", "gross_weight", "tare_weight", "bag_type_id", "bag_count", "bag_unit_kg",
              "quality_line_ids", "company_id"}

    def write(self, vals):
        if self.LOCKED & set(vals) and any(g.state in ("accepted", "done", "rejected", "cancel") for g in self):
            raise UserError(self.env._("This slip is closed for changes. Set it back to At Gate first, if you still can."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_if_open(self):
        if any(g.state not in ("draft", "cancel") for g in self):
            raise UserError(self.env._("Only a slip that is still at the gate, or cancelled, can be deleted."))

    # ---------------------------------------------------------------- actions
    def action_weighed(self):
        for gate in self:
            if gate.state != "draft":
                raise UserError(self.env._("%s has already been weighed.", gate.name))
            if not gate.partner_id:
                raise UserError(self.env._("Choose the party first."))
            if float_compare(gate.gross_weight, gate.tare_weight, precision_digits=3) <= 0:
                raise UserError(self.env._("The gross weight must be more than the tare weight."))
            if gate.net_kg <= 0:
                raise UserError(self.env._("Nothing is left after taking off the bags' own weight."))
            if gate.purpose in ("job_in", "job_out") and not gate.contract_id:
                raise UserError(self.env._("Choose the job milling or CMR order."))
            if gate.purpose == "sale" and not gate.picking_id:
                raise UserError(self.env._("Choose the delivery order this vehicle is taking."))
            if gate.purpose != "sale" and not gate.product_id:
                raise UserError(self.env._("Choose the product first."))
            if gate.product_id:
                self._check_weight_product(gate.product_id)
            gate.state = "weighed"

    def action_accept(self):
        """Accept incoming grain. Customer grain goes to the godown now; bought grain with its purchase slip."""
        for gate in self:
            if gate.state != "weighed" or gate.direction != "in":
                raise UserError(self.env._("Weigh the vehicle before accepting the grain."))
            if gate.beyond_reject and not self.env.user.has_group("scidecs_rice_mill.group_mill_manager"):
                raise UserError(self.env._(
                    "A quality result is beyond the rejection limit. Only a mill manager can accept this load."))
            if gate.purpose == "purchase":
                gate.state = "accepted"
                continue
            if gate.contract_id.state != "open":
                raise UserError(self.env._("%s is not open.", gate.contract_id.name))
            if gate.product_id != gate.contract_id.product_id:
                raise UserError(self.env._("%(order)s is for %(product)s.", order=gate.contract_id.name,
                                           product=gate.contract_id.product_id.display_name))
            gate._receive_customer_grain()
            gate._finish()

    def _receive_customer_grain(self):
        self.ensure_one()
        warehouse = self._warehouse(self.company_id, self.location_id)
        source = self.partner_id.with_company(self.company_id).property_stock_customer
        lot = self._get_lot(self.product_id, self.name, self.company_id, self.variety_id, self.contract_id.season_id)
        self.transfer_id = self._create_transfer(
            warehouse.in_type_id, self.partner_id, source, self.location_id, self.product_id,
            [(source, lot, self.partner_id, self.net_kg)], self.name)

    def action_dispatch(self):
        for gate in self:
            if gate.state != "weighed" or gate.direction != "out":
                raise UserError(self.env._("Weigh the loaded vehicle first."))
            if gate.purpose == "sale":
                gate._dispatch_sale()
            else:
                gate._dispatch_contract()
            gate._finish()

    def _dispatch_sale(self):
        """Set the delivery order to the weighed quantity and validate it."""
        picking = self.picking_id
        if picking.state == "done":
            return
        moves = self._open_moves()
        if len(moves) != 1:
            raise UserError(self.env._(
                "%s has several products. Enter what was loaded and validate it there, then complete this slip.",
                picking.name))
        if picking.state not in ("confirmed", "assigned"):
            raise UserError(self.env._("%s is not ready yet.", picking.name))
        self._check_weight_product(moves.product_id)
        moves.move_line_ids.unlink()
        source = self.location_id if self.location_id._child_of(picking.location_id) else picking.location_id
        allocation = self._allocate(moves.product_id, source, self.net_kg, [False], self.lot_id)
        self._set_move_lines(moves, allocation)
        self._validate_picking(picking, self.keep_backorder)
        self.transfer_id = picking

    def _dispatch_contract(self):
        contract = self.contract_id
        if contract.state != "open":
            raise UserError(self.env._("%s is not open.", contract.name))
        if float_compare(self.net_kg, contract.balance_qtl * 100, precision_digits=0) > 0:
            raise UserError(self.env._(
                "Only %(due).2f quintal is still due on %(order)s.", due=max(0, contract.balance_qtl),
                order=contract.name))
        # CMR: the agency's own rice first, then the mill's when the yield fell short.
        owners = [self.partner_id] + ([False] if contract.type == "cmr" else [])
        warehouse = self._warehouse(self.company_id, self.location_id)
        allocation = self._allocate(self.product_id, self.location_id, self.net_kg, owners, self.lot_id)
        self.transfer_id = self._create_transfer(
            warehouse.out_type_id, self.partner_id, self.location_id,
            self.partner_id.with_company(self.company_id).property_stock_customer, self.product_id, allocation,
            self.name)

    def _finish(self):
        for gate in self:
            gate.write({"state": "done", "date_done": fields.Datetime.now()})
            if gate.bag_type_id and gate.bag_count:
                self.env["rice.mill.bag.move"].create({
                    "gate_id": gate.id, "company_id": gate.company_id.id, "bag_type_id": gate.bag_type_id.id,
                    "partner_id": gate.partner_id.id, "count": gate.bag_count,
                    "reason": "grain_in" if gate.direction == "in" else "dispatch",
                })

    def action_reject(self):
        if any(g.state != "weighed" or g.direction != "in" for g in self):
            raise UserError(self.env._("Only grain that has been weighed and not yet accepted can be rejected."))
        self.write({"state": "rejected", "date_done": fields.Datetime.now()})

    def action_cancel(self):
        if any(g.state == "done" for g in self):
            raise UserError(self.env._("This slip has already moved stock. Correct it with a return in Inventory."))
        self._check_no_slip()
        self.state = "cancel"

    def action_reset(self):
        if any(g.state == "done" for g in self):
            raise UserError(self.env._("This slip has already moved stock. Correct it with a return in Inventory."))
        self._check_no_slip()
        self.write({"state": "draft", "date_done": False})

    def _check_no_slip(self):
        # A gate operator may not see purchase slips, but must still be stopped by one: only its existence is used.
        if self.env["rice.mill.purchase.line"].sudo().search_count(
                [("gate_id", "in", self.ids), ("slip_id.state", "!=", "cancel")]):
            raise UserError(self.env._("This load is already on a purchase slip. Cancel that slip first."))

    def action_create_slip(self):
        """One purchase slip for the selected accepted loads of one farmer."""
        if any(g.state != "accepted" or g.purpose != "purchase" for g in self):
            raise UserError(self.env._("Select accepted purchase loads."))
        if len(self.partner_id) != 1 or len(self.company_id) != 1:
            raise UserError(self.env._("Select loads of one seller at a time."))
        self._check_no_slip()
        slip = self.env["rice.mill.purchase"].create({
            "partner_id": self.partner_id.id, "company_id": self.company_id.id, "agent_id": self.agent_id[:1].id,
            "line_ids": [(0, 0, {"gate_id": gate.id}) for gate in self.sorted("date")],
        })
        return self._open(slip, self.env._("Purchase Slip"))

    def action_view_slip(self):
        return self._open(self.slip_id, self.env._("Purchase Slip"))

    def action_view_transfer(self):
        return self._open(self.transfer_id, self.env._("Transfer"))


class RiceMillQualityLine(models.Model):
    _name = "rice.mill.quality.line"
    _description = "Quality Check Line"
    _order = "sequence, id"

    gate_id = fields.Many2one("rice.mill.gate", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="gate_id.company_id", store=True)
    parameter_id = fields.Many2one("rice.mill.quality.parameter", required=True, ondelete="restrict")
    sequence = fields.Integer(related="parameter_id.sequence", store=True)
    unit = fields.Char(related="parameter_id.unit")
    value = fields.Float("Result", digits=(16, 2))
    # Copied from the parameter so that a later change of the rules leaves old slips alone.
    direction = fields.Selection([("max", "Above"), ("min", "Below")], compute="_compute_rule", store=True)
    limit = fields.Float("Allowed", digits=(16, 2), compute="_compute_rule", store=True)
    method = fields.Selection([
        ("none", "Record only"), ("weight", "% of weight"), ("price_percent", "% of price"),
        ("price_amount", "Amount per quintal")], "Deduct", compute="_compute_rule", store=True)
    factor = fields.Float("Per Point", digits=(16, 3), compute="_compute_rule", store=True)
    reject_limit = fields.Float(digits=(16, 2), compute="_compute_rule", store=True)
    deduction = fields.Float(digits=(16, 3), compute="_compute_deduction", store=True)
    beyond_reject = fields.Boolean(compute="_compute_deduction", store=True)

    @api.depends("parameter_id")
    def _compute_rule(self):
        for line in self:
            for name in ("direction", "limit", "method", "factor", "reject_limit"):
                line[name] = line.parameter_id[name]

    @api.depends("value", "direction", "limit", "method", "factor", "reject_limit")
    def _compute_deduction(self):
        for line in self:
            tested = bool(line.value)
            low = line.direction == "min"
            excess = max(0.0, line.limit - line.value if low else line.value - line.limit) if tested else 0.0
            line.deduction = float_round(excess * line.factor, precision_digits=3) if line.method != "none" else 0.0
            line.beyond_reject = bool(tested and line.reject_limit and (
                line.value < line.reject_limit if low else line.value > line.reject_limit))

    @api.constrains("value")
    def _check_value(self):
        for line in self:
            if line.value < 0:
                raise ValidationError(self.env._("A quality result cannot be negative."))

    def _check_open(self):
        if any(line.gate_id.state not in ("draft", "weighed") for line in self):
            raise UserError(self.env._("The quality check is closed once the load is accepted or rejected."))

    def write(self, vals):
        if {"value", "parameter_id", "gate_id"} & set(vals):
            self._check_open()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_if_open(self):
        self._check_open()
