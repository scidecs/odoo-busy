# -*- coding: utf-8 -*-
"""Busy -> Odoo: apply records the agent read from Busy.

The agent sends ``{"kind": "master"|"voucher", "busy_type": int,
"busy_code": str, "xml": str}``: Busy's own XML (``GetMasterXML`` /
``GetVchXML``) for each object that is new or changed since its last scan.

Rules
* The direction set on the connection decides whether a record is applied.
* An object whose XML hash equals the last one seen is an echo: skipped.
* The first sighting of an object Odoo itself created in Busy only records
  the hash (Busy may add defaults to what Odoo sent).
* Odoo records are written with ``busy_no_sync`` so they never bounce back.
* A voucher already posted in Odoo is never rewritten from Busy: the change
  is logged for the accountant instead.
"""
import logging

from odoo import fields

from . import busy_xml
from ..models.compat import account_company_vals, account_domain_company, goods_type_vals

_logger = logging.getLogger(__name__)

# Busy group -> Odoo account type, for ledgers created from Busy.
GROUP_ACCOUNT_TYPE = {
    "bank accounts": "asset_cash",
    "cash-in-hand": "asset_cash",
    "current assets": "asset_current",
    "fixed assets": "asset_fixed",
    "investments": "asset_non_current",
    "loans & advances (asset)": "asset_current",
    "stock-in-hand": "asset_current",
    "securities & deposits (asset)": "asset_non_current",
    "capital account": "equity",
    "reserves & surplus": "equity",
    "current liabilities": "liability_current",
    "duties & taxes": "liability_current",
    "provisions/expenses payable": "liability_current",
    "loans (liability)": "liability_non_current",
    "secured loans": "liability_non_current",
    "unsecured loans": "liability_non_current",
    "bank o/d account": "liability_current",
    "sales account": "income",
    "income (direct/opr.)": "income",
    "income (indirect)": "income_other",
    "purchase account": "expense_direct_cost",
    "expenses (direct/mfg.)": "expense_direct_cost",
    "expenses (indirect/admn.)": "expense",
    "expenses (indirect)": "expense",
    "suspense account": "asset_current",
}


class SyncEngine:

    def __init__(self, env, instance):
        self.env = env(context=dict(env.context, busy_no_sync=True))
        self.instance = instance.with_env(self.env)
        self.Mapping = self.env["busy.mapping"].sudo()
        self.Log = self.env["busy.sync.log"].sudo()
        self.company = instance.company_id

    # -------------------------------------------------------------- entry
    def process(self, records):
        stats = {"processed": 0, "skipped": 0, "errors": 0}
        # Masters first, so vouchers in the same batch find their party/items.
        ordered = sorted(records or [], key=lambda r: 0 if r.get("kind") == "master" else 1)
        for rec in ordered:
            try:
                with self.env.cr.savepoint():
                    if rec.get("kind") == "master":
                        result = self.process_master(rec)
                    else:
                        result = self.process_voucher(rec)
                stats["processed" if result else "skipped"] += 1
            except Exception as e:  # noqa: BLE001 - reported per record
                stats["errors"] += 1
                self.Log.log(self.instance, "busy_to_odoo", None, "error",
                             "Busy %s %s could not be applied: %s"
                             % (rec.get("kind"), rec.get("busy_code"), e),
                             busy_ref=str(rec.get("busy_code") or ""))
        return stats

    def _echo(self, mapping, digest):
        """True when this Busy XML must not be applied."""
        if not mapping:
            return False
        if mapping.inbound_hash == digest:
            return True
        if mapping.last_origin == "odoo" and not mapping.inbound_hash:
            mapping.write({"inbound_hash": digest})
            return True
        return False

    # ------------------------------------------------------------ masters
    def process_master(self, rec):
        busy_type = int(rec.get("busy_type") or 0)
        data = busy_xml.parse_master(rec["xml"])
        if not data["name"]:
            raise ValueError("Busy master has no name.")
        if busy_type == self.instance.item_master_type or data["root"].lower() == "item":
            entity = "item"
        else:
            entity = "party" if self.instance.account_kind(data["parent_group"]) != "ledger" else "ledger"
        if not self.instance.pulls(entity):
            return False
        code = str(rec.get("busy_code") or "")
        digest = busy_xml.content_hash(rec["xml"])
        mapping = self.Mapping.for_busy(self.instance, entity, code)
        if self._echo(mapping, digest):
            return False
        record = mapping.record() if mapping else None
        if entity == "item":
            record = self._upsert_item(record, data)
        elif entity == "party":
            record = self._upsert_partner(record, data)
        else:
            record = self._upsert_account(record, data)
        mapping = self.Mapping.bind(self.instance, entity, record, busy_code=code,
                                    busy_name=data["name"], inbound_hash=digest, last_origin="busy")
        self._stamp_outbound(mapping, entity, record)
        return True

    def _stamp_outbound(self, mapping, entity, record):
        """Remember the XML Odoo would send for this record now, so saving it
        unchanged in Odoo does not write Busy's own data back to Busy."""
        from ..models import outbound
        try:
            if entity == "party":
                payload = busy_xml.build_master_xml("account", outbound.party_values(self.instance, record))
            elif entity == "item":
                payload = busy_xml.build_master_xml("item", outbound.item_values(self.instance, record))
            elif entity == "ledger":
                payload = busy_xml.build_master_xml("account", outbound.ledger_values(self.instance, record))
            else:
                payload = busy_xml.build_voucher_xml(entity, outbound.voucher_values(self.instance, record, entity))
        except Exception:  # noqa: BLE001 - only an optimisation
            return
        mapping.content_hash = busy_xml.content_hash(payload)

    def _state(self, name):
        if not name:
            return self.env["res.country.state"]
        india = self.env.ref("base.in", raise_if_not_found=False)
        domain = [("name", "=ilike", name.strip())]
        if india:
            domain.append(("country_id", "=", india.id))
        return self.env["res.country.state"].search(domain, limit=1)

    def _upsert_partner(self, partner, data):
        kind = self.instance.account_kind(data["parent_group"])
        vals = {
            "name": data["name"],
            "street": data["address1"] or False,
            "street2": data["address2"] or False,
            "city": data["address3"] or False,
            "zip": data["pincode"] or False,
            "email": data["email"] or False,
            "phone": data["mobile"] or False,
            "is_company": True,
        }
        state = self._state(data["state"])
        if state:
            vals.update(state_id=state.id, country_id=state.country_id.id)
        vals = {k: v for k, v in vals.items() if v or k == "name"}
        Partner = self.env["res.partner"].sudo()
        if not partner:
            partner = Partner.search([
                ("name", "=ilike", data["name"]), ("parent_id", "=", False),
                "|", ("company_id", "=", False), ("company_id", "=", self.company.id)], limit=1)
        if partner:
            partner.write(vals)
        else:
            vals["company_id"] = False
            partner = Partner.create(vals)
        if data["gstin"] and (partner.vat or "").upper() != data["gstin"].upper():
            try:
                with self.env.cr.savepoint():
                    partner.vat = data["gstin"].upper()
            except Exception as e:  # noqa: BLE001 - invalid GSTIN must not lose the party
                self.Log.log(self.instance, "busy_to_odoo", "party", "warning",
                             "GSTIN %s of %s was not accepted by Odoo: %s"
                             % (data["gstin"], data["name"], e))
        rank = "customer_rank" if kind == "customer" else "supplier_rank"
        if not partner[rank]:
            partner[rank] = 1
        return partner

    def _uom(self, name):
        if not name:
            return self.env["uom.uom"]
        return self.env["uom.uom"].search([("name", "=ilike", name.strip())], limit=1)

    def _upsert_item(self, product, data):
        vals = {"name": data["name"]}
        if data["alias"]:
            vals["default_code"] = data["alias"]
        if data["sale_price"]:
            vals["list_price"] = data["sale_price"]
        if data["purchase_price"]:
            vals["standard_price"] = data["purchase_price"]
        uom = self._uom(data["unit"])
        if data["hsn"] and "l10n_in_hsn_code" in self.env["product.template"]._fields:
            vals["l10n_in_hsn_code"] = data["hsn"]
        Product = self.env["product.product"].sudo()
        if not product:
            product = Product.search([
                "|", ("name", "=ilike", data["name"]),
                ("default_code", "=", data["alias"] or "\x00"),
                "|", ("company_id", "=", False), ("company_id", "=", self.company.id)], limit=1)
        if product:
            product.write(vals)
        else:
            vals.update(goods_type_vals(self.env))
            if uom:
                vals["uom_id"] = uom.id
            product = Product.create(vals)
        if data["unit"] and not uom:
            self.Log.log(self.instance, "busy_to_odoo", "item", "warning",
                         "Unit '%s' of item %s has no Odoo unit of the same name; the Odoo "
                         "default was kept." % (data["unit"], data["name"]))
        return product

    def _upsert_account(self, account, data):
        Account = self.env["account.account"].sudo()
        if not account:
            account = Account.search(
                [("name", "=ilike", data["name"])] + account_domain_company(self.env, self.company),
                limit=1)
        if account:
            if account.name != data["name"]:
                account.name = data["name"]
            return account
        account_type = GROUP_ACCOUNT_TYPE.get((data["parent_group"] or "").strip().lower(), "expense")
        code = self._free_code()
        vals = {"name": data["name"], "code": code, "account_type": account_type}
        vals.update(account_company_vals(self.env, self.company))
        return Account.create(vals)

    def _free_code(self):
        Account = self.env["account.account"].sudo()
        domain = account_domain_company(self.env, self.company)
        n = Account.search_count(domain) + 1
        while True:
            code = "BSY%04d" % n
            if not Account.search_count(domain + [("code", "=", code)]):
                return code
            n += 1

    # ----------------------------------------------------------- vouchers
    def process_voucher(self, rec):
        busy_type = int(rec.get("busy_type") or 0)
        data = busy_xml.parse_voucher(rec["xml"])
        busy_type = busy_type or data["vch_type"]
        if busy_type == self.instance.sale_vch_type:
            kind = "sale"
        elif busy_type == self.instance.purchase_vch_type:
            kind = "purchase"
        else:
            return False
        if not self.instance.pulls(kind):
            return False
        code = str(rec.get("busy_code") or "")
        digest = busy_xml.content_hash(rec["xml"])
        mapping = self.Mapping.for_busy(self.instance, kind, code)
        if self._echo(mapping, digest):
            return False
        if self.instance.scan_from and data["date"] and data["date"] < self.instance.scan_from:
            return False
        move = mapping.record() if mapping else None
        if move and move.state != "draft":
            self.Log.log(self.instance, "busy_to_odoo", kind, "warning",
                         "Busy voucher %s changed after %s was posted in Odoo. Odoo was not "
                         "changed; reset it to draft to accept the Busy version, or correct it "
                         "by hand." % (data["vch_no"] or code, move.name), busy_ref=code)
            mapping.write({"inbound_hash": digest})
            return False
        partner = self._party_for(data["party"], kind)
        move = self._write_move(move, kind, data, partner)
        mapping = self.Mapping.bind(self.instance, kind, move, busy_code=code,
                                    busy_name=data["vch_no"] or code, busy_vch_no=data["vch_no"],
                                    inbound_hash=digest, last_origin="busy")
        self._stamp_outbound(mapping, kind, move)
        if self.instance.inbound_post and move.state == "draft":
            move.action_post()
        return True

    def _party_for(self, name, kind):
        if not name:
            raise ValueError("Busy voucher has no party.")
        mapping = self.Mapping.for_busy_name(self.instance, ("party",), name)
        partner = mapping.record() if mapping else None
        if not partner:
            partner = self.env["res.partner"].sudo().search([
                ("name", "=ilike", name.strip()), ("parent_id", "=", False),
                "|", ("company_id", "=", False), ("company_id", "=", self.company.id)], limit=1)
        if not partner:
            partner = self.env["res.partner"].sudo().create({
                "name": name.strip(), "is_company": True,
                "customer_rank" if kind == "sale" else "supplier_rank": 1})
            self.Log.log(self.instance, "busy_to_odoo", "party", "info",
                         "Party %s was created from a Busy voucher." % name)
        return partner

    def _product_for(self, name):
        mapping = self.Mapping.for_busy_name(self.instance, ("item",), name)
        product = mapping.record() if mapping else None
        if not product:
            product = self.env["product.product"].sudo().search([
                ("name", "=ilike", name.strip()),
                "|", ("company_id", "=", False), ("company_id", "=", self.company.id)], limit=1)
        if not product:
            vals = {"name": name.strip()}
            vals.update(goods_type_vals(self.env))
            product = self.env["product.product"].sudo().create(vals)
            self.Log.log(self.instance, "busy_to_odoo", "item", "info",
                         "Item %s was created from a Busy voucher." % name)
        return product

    def _taxes_for(self, kind, percent, interstate):
        Tax = self.env["account.tax"].sudo()
        if not percent:
            return Tax
        domain = [("type_tax_use", "=", kind), ("company_id", "=", self.company.id),
                  ("amount_type", "in", ("percent", "group")), ("active", "=", True)]
        candidates = Tax.search(domain)

        def total(tax):
            if tax.amount_type == "group":
                return sum(c.amount for c in tax.children_tax_ids)
            return tax.amount
        matches = candidates.filtered(lambda t: abs(total(t) - percent) < 0.001)
        if not matches:
            raise ValueError("No %s tax of %s%% in Odoo." % (kind, busy_xml.fmt_num(percent)))
        igst = matches.filtered(lambda t: "igst" in (t.name or "").lower())
        if interstate and igst:
            return igst[:1]
        local = matches - igst
        return (local or matches)[:1]

    def _write_move(self, move, kind, data, partner):
        interstate = (data["stpt_name"] or "").strip().upper().startswith("I/")
        lines = []
        for item in data["items"]:
            product = self._product_for(item["item"])
            taxes = self._taxes_for(kind, item["tax_percent"], interstate)
            lines.append((0, 0, {
                "product_id": product.id,
                "name": item["item"],
                "quantity": item["qty"] or 1.0,
                "price_unit": item["price"] if item["qty"] else item["amount"],
                "tax_ids": [(6, 0, taxes.ids)],
            }))
        if not lines:
            raise ValueError("Busy voucher has no item lines.")
        journal = self.instance.sale_journal_id if kind == "sale" else self.instance.purchase_journal_id
        vals = {
            "partner_id": partner.id,
            "invoice_date": data["date"] or fields.Date.context_today(self.instance),
            "ref": data["vch_no"] or False,
        }
        if journal:
            vals["journal_id"] = journal.id
        Move = self.env["account.move"].sudo().with_company(self.company)
        if move:
            move.invoice_line_ids.unlink()
            vals["invoice_line_ids"] = lines
            move.write(vals)
        else:
            vals.update(move_type="out_invoice" if kind == "sale" else "in_invoice",
                        company_id=self.company.id, invoice_line_ids=lines)
            move = Move.create(vals)
        return move
