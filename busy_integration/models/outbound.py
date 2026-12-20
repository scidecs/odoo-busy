# -*- coding: utf-8 -*-
"""Odoo -> Busy: turn Odoo records into Busy XML and queue them.

Every enqueue goes through :func:`_queue`, which
* skips a payload identical to the last one Busy accepted for the record,
* keeps one unsent delivery per record (a newer payload replaces it),
* chooses ``add`` or ``modify`` from the identity map.
"""
from odoo import fields

from ..services import busy_xml
from .compat import partner_mobile, product_hsn

PRIORITY_MASTER = 10
PRIORITY_VOUCHER = 20

# Odoo account type -> Busy group for ledgers created from Odoo.
ACCOUNT_TYPE_GROUP = {
    "asset_cash": "Bank Accounts",
    "asset_current": "Current Assets",
    "asset_non_current": "Fixed Assets",
    "asset_prepayments": "Current Assets",
    "asset_fixed": "Fixed Assets",
    "liability_current": "Current Liabilities",
    "liability_non_current": "Loans (Liability)",
    "liability_credit_card": "Current Liabilities",
    "equity": "Capital Account",
    "equity_unaffected": "Reserves & Surplus",
    "income": "Sales Account",
    "income_other": "Income (Indirect)",
    "expense": "Expenses (Indirect)",
    "expense_direct_cost": "Purchase Account",
    "expense_depreciation": "Expenses (Indirect)",
    "off_balance": "Suspense Account",
}


def _queue(instance, entity, record, payload, priority, busy_type, busy_name=None):
    env = record.env
    Mapping = env["busy.mapping"].sudo()
    Queue = env["busy.sync.queue"].sudo()
    mapping = Mapping.for_record(instance, entity, record)
    digest = busy_xml.content_hash(payload)
    if mapping and mapping.busy_code and mapping.content_hash == digest:
        return False
    operation = "modify" if mapping and mapping.busy_code else "add"
    vals = {
        "payload": payload,
        "payload_hash": digest,
        "operation": operation,
        "busy_code": mapping.busy_code if operation == "modify" else False,
        "busy_type": busy_type,
        "record_name": (busy_name or record.display_name or "")[:250],
    }
    pending = Queue.search([
        ("instance_id", "=", instance.id), ("entity", "=", entity),
        ("odoo_model", "=", record._name), ("odoo_res_id", "=", record.id),
        ("state", "in", ("pending", "failed")), ("operation", "!=", "delete"),
    ], order="id desc", limit=1)
    if pending:
        if pending.payload_hash == digest and pending.state == "pending":
            return pending
        pending.write(dict(vals, state="pending", attempts=0, error=False))
        return pending
    # Same content already with the agent: wait for its acknowledgement.
    if Queue.search_count([
        ("instance_id", "=", instance.id), ("entity", "=", entity),
        ("odoo_model", "=", record._name), ("odoo_res_id", "=", record.id),
        ("state", "=", "sent"), ("payload_hash", "=", digest),
    ]):
        return False
    if not mapping:
        Mapping.bind(instance, entity, record, busy_name=busy_name, last_origin="odoo")
    elif busy_name and not mapping.busy_code:
        mapping.busy_name = busy_name
    return Queue.create(dict(vals, instance_id=instance.id, entity=entity, priority=priority,
                             odoo_model=record._name, odoo_res_id=record.id))


def busy_name_for(instance, entity, record, default):
    """Name Busy knows the record by: the linked name once bound."""
    mapping = record.env["busy.mapping"].sudo().for_record(instance, entity, record)
    if mapping and mapping.busy_code and mapping.busy_name:
        return mapping.busy_name
    return default


# -------------------------------------------------------------------- masters
def party_values(instance, partner):
    partner = partner.commercial_partner_id
    name = busy_name_for(instance, "party", partner, partner.name)
    city_line = " ".join(p for p in (partner.city, partner.zip) if p)
    return {
        "name": name,
        "print_name": partner.name,
        "parent_group": instance.party_group(partner),
        "address1": partner.street or "",
        "address2": partner.street2 or "",
        "address3": city_line,
        "state": partner.state_id.name or "",
        "pincode": partner.zip or "",
        "gstin": (partner.vat or "").upper() if (partner.country_id.code in (False, "IN")) else "",
        "pan": getattr(partner, "l10n_in_pan", "") or "",
        "mobile": partner_mobile(partner),
        "email": partner.email or "",
    }


def enqueue_party(instance, partner):
    partner = partner.commercial_partner_id
    if not partner.name:
        return False
    values = party_values(instance, partner)
    payload = busy_xml.build_master_xml("account", values)
    return _queue(instance, "party", partner, payload, PRIORITY_MASTER,
                  instance.account_master_type, busy_name=values["name"])


def item_values(instance, product):
    name = busy_name_for(instance, "item", product, product.display_name)
    return {
        "name": name,
        "print_name": product.name,
        "alias": product.default_code or "",
        "parent_group": instance.item_group or "",
        "unit": product.uom_id.name or "",
        "hsn": product_hsn(product.product_tmpl_id),
        "sale_price": product.lst_price or 0.0,
        "purchase_price": product.standard_price or 0.0,
    }


def enqueue_item(instance, product):
    if not product.name:
        return False
    values = item_values(instance, product)
    payload = busy_xml.build_master_xml("item", values)
    return _queue(instance, "item", product, payload, PRIORITY_MASTER,
                  instance.item_master_type, busy_name=values["name"])


def ledger_values(instance, account):
    name = busy_name_for(instance, "ledger", account, account.name)
    return {
        "name": name,
        "print_name": account.name,
        "alias": account.code or "",
        "parent_group": ACCOUNT_TYPE_GROUP.get(account.account_type, "Suspense Account"),
    }


def enqueue_ledger(instance, account):
    if account.account_type in ("asset_receivable", "liability_payable"):
        return False  # parties carry receivables and payables in Busy
    values = ledger_values(instance, account)
    payload = busy_xml.build_master_xml("account", values)
    return _queue(instance, "ledger", account, payload, PRIORITY_MASTER,
                  instance.account_master_type, busy_name=values["name"])


# ------------------------------------------------------------------- vouchers
def _flatten_taxes(taxes):
    flat = taxes.browse()
    for tax in taxes:
        flat |= _flatten_taxes(tax.children_tax_ids) if tax.amount_type == "group" else tax
    return flat


def _is_interstate(move):
    company_state = move.company_id.state_id
    place = getattr(move, "l10n_in_state_id", False)
    partner_state = place or move.partner_id.commercial_partner_id.state_id
    if not company_state or not partner_state:
        return False
    return partner_state != company_state


def voucher_values(instance, move, kind):
    lines = move.invoice_line_ids.filtered(lambda l: l.display_type in (False, "product"))
    items = []
    for line in lines:
        product = line.product_id
        if product:
            item_name = busy_name_for(instance, "item", product, product.display_name)
        elif instance.service_item:
            item_name = instance.service_item
        else:
            raise ValueError("Line '%s' has no product. Set an 'Item for lines without a product' "
                             "on the Busy connection." % (line.name or "").strip()[:60])
        qty = line.quantity or 0.0
        subtotal = line.price_subtotal
        tax_amount = round(line.price_total - line.price_subtotal, 2)
        tax_percent = sum(t.amount for t in _flatten_taxes(line.tax_ids) if t.amount_type == "percent")
        items.append({
            "item": item_name,
            "unit": (line.product_uom_id.name if "product_uom_id" in line._fields else "") or "",
            "qty": qty,
            "price": round(subtotal / qty, 4) if qty else subtotal,
            "amount": subtotal,
            "tax_percent": tax_percent,
            "tax_amount": tax_amount,
        })
    partner = move.partner_id.commercial_partner_id
    interstate = _is_interstate(move)
    if kind == "sale":
        stpt = instance.interstate_sale_type if interstate else instance.local_sale_type
        series, vch_type = instance.sale_series, instance.sale_vch_type
        vch_no = move.name
    else:
        stpt = instance.interstate_purchase_type if interstate else instance.local_purchase_type
        series, vch_type = instance.purchase_series, instance.purchase_vch_type
        vch_no = move.ref or move.name
    mapping = move.env["busy.mapping"].sudo().for_record(instance, kind, move)
    if mapping and mapping.busy_vch_no:
        vch_no = mapping.busy_vch_no  # keep Busy's number for a voucher Busy already holds
    return {
        "series": series,
        "date": move.invoice_date or move.date,
        "vch_type": vch_type,
        "vch_no": vch_no,
        "stpt_name": stpt,
        "party": busy_name_for(instance, "party", partner, partner.name),
        "material_centre": instance.material_centre or "",
        "items": items,
    }


def enqueue_voucher(instance, move, kind):
    # Busy saves a voucher only when its party and items exist there.
    partner = move.partner_id.commercial_partner_id
    if instance.pushes("party"):
        enqueue_party(instance, partner)
    if instance.pushes("item"):
        for product in move.invoice_line_ids.product_id:
            enqueue_item(instance, product)
    values = voucher_values(instance, move, kind)
    payload = busy_xml.build_voucher_xml(kind, values)
    return _queue(instance, kind, move, payload, PRIORITY_VOUCHER, values["vch_type"],
                  busy_name=values["vch_no"])


def enqueue_voucher_delete(instance, move, kind):
    """Remove from Busy a voucher Odoo no longer has in its books."""
    env = move.env
    Mapping = env["busy.mapping"].sudo()
    Queue = env["busy.sync.queue"].sudo()
    mapping = Mapping.for_record(instance, kind, move)
    unsent = Queue.search([
        ("instance_id", "=", instance.id), ("entity", "=", kind),
        ("odoo_model", "=", move._name), ("odoo_res_id", "=", move.id),
        ("state", "in", ("pending", "failed")),
    ])
    unsent.unlink()
    if not mapping:
        return False
    if not mapping.busy_code:
        mapping.unlink()  # never reached Busy
        return False
    return Queue.create({
        "instance_id": instance.id, "entity": kind, "operation": "delete",
        "priority": PRIORITY_VOUCHER, "busy_code": mapping.busy_code,
        "busy_type": instance.sale_vch_type if kind == "sale" else instance.purchase_vch_type,
        "odoo_model": move._name, "odoo_res_id": move.id,
        "record_name": mapping.busy_vch_no or mapping.busy_name or move.display_name,
        "payload": False, "payload_hash": False,
    })


def safe(instance, entity, record, func, *args):
    """Run an enqueue without ever blocking the user's Odoo action."""
    try:
        with record.env.cr.savepoint():
            return func(instance, *args)
    except Exception as e:  # noqa: BLE001 - logged for the operator
        record.env["busy.sync.log"].log(
            instance, "odoo_to_busy", entity, "error",
            "%s could not be queued for Busy: %s" % (record.display_name, e))
        return False


def now():
    return fields.Datetime.now()
