# -*- coding: utf-8 -*-
"""Daily mill register: everything that came in, was milled and went out between two dates."""
from datetime import datetime, time, timedelta

from odoo import _
import pytz

from odoo import api, fields, models
from odoo.exceptions import UserError


class RiceMillDailyRegister(models.TransientModel):
    _name = "rice.mill.daily.register"
    _description = "Daily Mill Register"

    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    date_from = fields.Date("From", required=True, default=fields.Date.context_today)
    date_to = fields.Date("To", required=True, default=fields.Date.context_today)

    def _utc(self, date):
        zone = pytz.timezone(self.env.user.tz or "UTC")
        return zone.localize(datetime.combine(date, time.min)).astimezone(pytz.utc).replace(tzinfo=None)

    def _get_data(self):
        """Documents and totals of the period, with the rights of the user who prints it."""
        self.ensure_one()
        if self.date_to < self.date_from:
            raise UserError(_("The register must end after it starts."))
        company = [("company_id", "=", self.company_id.id)]
        days = company + [("date", ">=", self.date_from), ("date", "<=", self.date_to)]
        gates = self.env["rice.mill.gate"].search(company + [
            ("date_done", ">=", self._utc(self.date_from)),
            ("date_done", "<", self._utc(self.date_to + timedelta(days=1))), ("state", "=", "done")], order="date_done")
        batches = self.env["rice.mill.batch"].search(days + [("state", "=", "done")], order="date, id")
        slips = self.env["rice.mill.purchase"].search(days + [("state", "in", ("received", "billed"))], order="date, id")
        outputs = {}
        for output in batches.output_ids.filtered("quantity_qtl"):
            outputs.setdefault(output.product_id, [0.0, 0.0])
            outputs[output.product_id][0] += output.quantity_qtl
            outputs[output.product_id][1] += output.value
        grain = sum(batches.mapped("input_qtl"))
        bag_types = self.env["rice.mill.bag.type"].with_context(active_test=False).search([])
        bags = []
        for bag in bag_types:
            moves = self.env["rice.mill.bag.move"].search(
                company + [("bag_type_id", "=", bag.id), ("date", "<=", self.date_to)])
            if not moves:
                continue
            period = moves.filtered(lambda m: m.date >= self.date_from)
            bags.append({
                "name": bag.name,
                "opening": sum((moves - period).mapped("quantity")),
                "in": sum(m.quantity for m in period if m.quantity > 0),
                "out": -sum(m.quantity for m in period if m.quantity < 0),
                "closing": sum(moves.mapped("quantity")),
            })
        return {
            "incoming": gates.filtered(lambda g: g.direction == "in"),
            "outgoing": gates.filtered(lambda g: g.direction == "out"),
            "slips": slips,
            "batches": batches,
            "outputs": [(product, qty, qty / grain * 100 if grain else 0, value)
                        for product, (qty, value) in outputs.items()],
            "grain_qtl": grain,
            "loss_qtl": sum(batches.mapped("loss_qtl")),
            "bags": bags,
        }

    def action_print(self):
        return self.env.ref("scidecs_rice_mill.report_daily_register").report_action(self)

    def action_preview(self):
        return self.env.ref("scidecs_rice_mill.report_daily_register_html").report_action(self)


class DailyRegisterReport(models.AbstractModel):
    _name = "report.scidecs_rice_mill.daily_register"
    _description = "Daily Mill Register Report"

    @api.model
    def _get_report_values(self, docids, data=None):
        docs = self.env["rice.mill.daily.register"].browse(docids)
        return {"doc_ids": docids, "doc_model": docs._name, "docs": docs}
