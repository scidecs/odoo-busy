# -*- coding: utf-8 -*-
import logging

from odoo import api, fields, models

from .busy_mapping import ENTITY_SELECTION

_logger = logging.getLogger(__name__)


class BusySyncLog(models.Model):
    _name = "busy.sync.log"
    _description = "Busy sync log"
    _order = "id desc"

    instance_id = fields.Many2one("busy.instance", string="Connection", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="instance_id.company_id", store=True)
    direction = fields.Selection(
        [("odoo_to_busy", "Odoo → Busy"), ("busy_to_odoo", "Busy → Odoo")], required=True)
    entity = fields.Selection(ENTITY_SELECTION, string="Type")
    level = fields.Selection(
        [("info", "Info"), ("warning", "Warning"), ("error", "Error")], default="info", required=True)
    busy_ref = fields.Char(string="Busy reference")
    message = fields.Text()

    @api.model
    def log(self, instance, direction, entity, level, message, busy_ref=None):
        if level == "error":
            _logger.warning("Busy %s %s: %s", direction, entity, message)
        return self.sudo().create({
            "instance_id": instance.id, "direction": direction, "entity": entity or False,
            "level": level, "message": message, "busy_ref": busy_ref or False,
        })

    @api.model
    def _cron_cleanup(self, days=90):
        """Delete finished queue items and logs older than ``days``."""
        cutoff = fields.Datetime.subtract(fields.Datetime.now(), days=days)
        self.env["busy.sync.queue"].sudo().search(
            [("state", "=", "done"), ("done_at", "<", cutoff)]).unlink()
        self.sudo().search([("create_date", "<", cutoff)]).unlink()
