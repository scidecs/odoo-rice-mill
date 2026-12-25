# -*- coding: utf-8 -*-
"""Weights, stock allocation and transfers shared by the mill documents.

Every weight is compared and moved in kilograms. Documents show the unit the user picked.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare, float_round

from .compat import MOVE_LINE_UOM, MOVE_UOM, is_stocked, same_uom_family

WEIGHT_DIGITS = (16, 3)
KG_PER_QUINTAL = 100.0


class RiceMillMixin(models.AbstractModel):
    _name = "rice.mill.mixin"
    _description = "Rice mill: shared helpers"

    # ---------------------------------------------------------------- weights
    @api.model
    def _uom_kg(self):
        return self.env.ref("uom.product_uom_kgm")

    @api.model
    def _uom_quintal(self):
        return self.env.ref("scidecs_rice_mill.uom_quintal")

    @api.model
    def _weight_uoms(self):
        return self._uom_kg() | self._uom_quintal() | self.env.ref("uom.product_uom_ton")

    @api.model
    def _to_kg(self, qty, uom):
        kg = self._uom_kg()
        if not uom or uom == kg:
            return qty or 0.0
        return float_round(uom._compute_quantity(qty or 0.0, kg, round=False), precision_digits=3)

    @api.model
    def _from_kg(self, qty, uom):
        kg = self._uom_kg()
        if not uom or uom == kg:
            return qty or 0.0
        return float_round(kg._compute_quantity(qty or 0.0, uom, round=False), precision_digits=3)

    @api.model
    def _check_weight_product(self, product):
        """Mill documents only make sense for storable products kept in a weight unit."""
        for item in product:
            if not same_uom_family(item.uom_id, self._uom_kg()):
                raise UserError(self.env._(
                    "%s is not kept in a weight unit. Set its unit to kg, quintal or tonne.", item.display_name))
            if not is_stocked(item):
                raise UserError(self.env._(
                    "%s does not track inventory. Turn on Track Inventory on the product first.", item.display_name))
            if item.tracking == "serial":
                raise UserError(self.env._(
                    "%s is tracked by serial number. Grain must be tracked by lot, or not at all.", item.display_name))

    # ------------------------------------------------------------------ stock
    @api.model
    def _get_lot(self, product, name, company, variety=None, season=None):
        """The lot called ``name`` for this product, created when missing. Empty for untracked products."""
        Lot = self.env["stock.lot"]
        if product.tracking != "lot":
            return Lot
        lot = Lot.search([("product_id", "=", product.id), ("name", "=", name),
                          ("company_id", "in", (False, company.id))], limit=1)
        return lot or Lot.create({
            "product_id": product.id, "name": name, "company_id": company.id,
            "rice_mill_variety_id": variety.id if variety else False,
            "rice_mill_season_id": season.id if season else False,
        })

    @api.model
    def _free_kg(self, product, location, lot=None, owner=None):
        """Unreserved weight of exactly this lot, place and owner."""
        qty = self.env["stock.quant"]._get_available_quantity(
            product, location, lot_id=lot or None, owner_id=owner or None, strict=True)
        return self._to_kg(qty, product.uom_id)

    @api.model
    def _allocate(self, product, location, kg, owners, lot=None):
        """Split ``kg`` over the free stock under ``location``, oldest first and owner by owner.

        Returns ``[(location, lot, owner, kg)]`` or raises when there is not enough.
        """
        Partner = self.env["res.partner"]
        found, missing = [], kg
        for owner in owners:
            domain = [("product_id", "=", product.id), ("location_id", "child_of", location.id),
                      ("location_id.usage", "=", "internal"), ("quantity", ">", 0),
                      ("owner_id", "=", owner.id if owner else False)]
            if lot:
                domain.append(("lot_id", "=", lot.id))
            for quant in self.env["stock.quant"].search(domain, order="in_date, id"):
                free = float_round(self._to_kg(quant.quantity - quant.reserved_quantity, product.uom_id),
                                   precision_digits=2)
                take = min(free, missing)
                if float_compare(take, 0, precision_digits=2) <= 0:
                    continue
                found.append((quant.location_id, quant.lot_id, owner or Partner, take))
                missing = float_round(missing - take, precision_digits=2)
                if not missing:
                    return found
        raise UserError(self.env._(
            "Not enough %(product)s in %(place)s: %(kg).2f kg more is needed.",
            product=product.display_name, place=location.display_name, kg=missing))

    @api.model
    def _set_move_lines(self, move, allocation, dest=None):
        """Replace what Odoo proposed on ``move`` by ``[(location, lot, owner, kg)]``."""
        move.move_line_ids.unlink()
        kg = self._uom_kg()
        for location, lot, owner, qty in allocation:
            self.env["stock.move.line"].create({
                "move_id": move.id, "picking_id": move.picking_id.id, "company_id": move.company_id.id,
                "product_id": move.product_id.id, MOVE_LINE_UOM: kg.id, "quantity": qty,
                "lot_id": lot.id if lot else False, "owner_id": owner.id if owner else False,
                "location_id": location.id, "location_dest_id": (dest or move.location_dest_id).id,
            })
        move.picked = True

    @api.model
    def _validate_picking(self, picking, keep_backorder=False):
        ctx = {"skip_backorder": True, "skip_sms": True, "skip_expired": True}
        if not keep_backorder:
            ctx["picking_ids_not_to_backorder"] = picking.ids
        picking.with_context(**ctx).button_validate()
        if picking.state != "done":
            raise UserError(self.env._(
                "Odoo could not validate the transfer %s. Open it and complete it there first.", picking.name))

    @api.model
    def _create_transfer(self, picking_type, partner, source, dest, product, allocation, origin):
        """Create and validate a transfer for one product. Allocation as in ``_set_move_lines``."""
        kg = self._uom_kg()
        total = float_round(sum(line[3] for line in allocation), precision_digits=2)
        move = {"product_id": product.id, "product_uom_qty": total, MOVE_UOM: kg.id,
                "location_id": source.id, "location_dest_id": dest.id, "company_id": picking_type.company_id.id}
        if "name" in self.env["stock.move"]._fields:
            move["name"] = product.display_name
        picking = self.env["stock.picking"].create({
            "picking_type_id": picking_type.id, "partner_id": partner.id, "location_id": source.id,
            "location_dest_id": dest.id, "origin": origin, "company_id": picking_type.company_id.id,
            "move_ids": [(0, 0, move)],
        })
        picking.action_confirm()
        self._set_move_lines(picking.move_ids, allocation, dest)
        self._validate_picking(picking)
        return picking

    @api.model
    def _warehouse(self, company, location=None):
        warehouse = location.warehouse_id if location else self.env["stock.warehouse"]
        warehouse = warehouse or self.env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
        if not warehouse:
            raise UserError(self.env._("Create a warehouse for %s first.", company.display_name))
        return warehouse

    # ---------------------------------------------------------------- screens
    def _open(self, records, name, **extra):
        action = {"type": "ir.actions.act_window", "name": name, "res_model": records._name,
                  "context": {"create": False}}
        if len(records) == 1:
            action.update(view_mode="form", views=[(False, "form")], res_id=records.id)
        else:
            action.update({"view_mode": "list,form", "views": [(False, "list"), (False, "form")],
                           "domain": [("id", "in", records.ids)]})
        action.update(extra)
        return action

    @api.model
    def _default_season(self, date=None, company=None):
        date = date or fields.Date.context_today(self)
        company = company or self.env.company
        return self.env["rice.mill.season"].search([
            ("company_id", "=", company.id), ("date_start", "<=", date), ("date_end", ">=", date)], limit=1)
