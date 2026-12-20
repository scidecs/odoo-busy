# -*- coding: utf-8 -*-
"""Sales invoices and purchase bills -> Busy Sale / Purchase vouchers.

* post           -> add (first time) or modify (already in Busy)
* reset to draft -> delete in Busy (a draft is not in Odoo's books either)
* cancel, delete -> delete in Busy
* re-post        -> add again
"""
from odoo import models

from . import outbound

KINDS = {"out_invoice": "sale", "in_invoice": "purchase"}


class AccountMove(models.Model):
    _inherit = "account.move"

    def _busy_kind(self):
        return KINDS.get(self.move_type)

    def _busy_instance(self, kind):
        return self.env["busy.instance"].sudo().for_company(self.company_id, kind, push=True)

    def action_post(self):
        res = super().action_post()
        if not self.env.context.get("busy_no_sync"):
            for move in self.filtered(lambda m: m.state == "posted"):
                kind = move._busy_kind()
                instance = kind and move._busy_instance(kind)
                if instance:
                    outbound.safe(instance, kind, move, outbound.enqueue_voucher, move, kind)
        return res

    def button_draft(self):
        self._busy_remove()
        return super().button_draft()

    def button_cancel(self):
        self._busy_remove()
        return super().button_cancel()

    def unlink(self):
        self._busy_remove()
        return super().unlink()

    def _busy_remove(self):
        if self.env.context.get("busy_no_sync"):
            return
        for move in self:
            kind = move._busy_kind()
            instance = kind and move._busy_instance(kind)
            if instance:
                outbound.safe(instance, kind, move, outbound.enqueue_voucher_delete, move, kind)
