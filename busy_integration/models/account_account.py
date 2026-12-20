# -*- coding: utf-8 -*-
from odoo import api, models

from . import outbound


class AccountAccount(models.Model):
    _inherit = "account.account"

    @api.model_create_multi
    def create(self, vals_list):
        accounts = super().create(vals_list)
        accounts._busy_enqueue()
        return accounts

    def write(self, vals):
        res = super().write(vals)
        if {"name", "code", "account_type"}.intersection(vals):
            self._busy_enqueue()
        return res

    def _busy_enqueue(self):
        if self.env.context.get("busy_no_sync"):
            return
        Instance = self.env["busy.instance"].sudo()
        for account in self:
            companies = account.company_ids if "company_ids" in account._fields else account.company_id
            for company in companies:
                instance = Instance.for_company(company, "ledger", push=True)
                if instance:
                    outbound.safe(instance, "ledger", account, outbound.enqueue_ledger, account)
