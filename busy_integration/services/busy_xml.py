# -*- coding: utf-8 -*-
"""Build and read the XML that BUSY's integration component exchanges.

BUSY (Busy Infotech) ships a COM component with its client
(``Busy2L21.CFixedInterface`` for Busy 21). The on-premise agent calls it:
``AddVchFromXML`` / ``ModifyVchFromXMLByCode`` / ``GetVchXML`` for vouchers and
``AddMasterFromXML`` / ``ModifyMasterFromXMLByCode`` / ``GetMasterXML`` for
masters. Odoo never calls COM; it only builds and reads XML here.

Voucher tags (``VchSeriesName``, ``Date``, ``VchType``, ``VchNo``,
``STPTName``, ``MasterName1``, ``MasterName2``, ``ItemEntries/ItemDetail``…)
follow XML that production integrations send to Busy. Master tags are kept
in :data:`MASTER_TAGS` so they can be corrected in one place after comparing
with Busy's own ``GetMasterXML`` output (the agent's format probe uploads it).

Reading is deliberately tolerant: tags are matched case-insensitively,
anywhere in the document, through alias lists.
"""
import hashlib
import re
from datetime import date, datetime
from xml.etree import ElementTree as ET

# Busy voucher types (Tran1.VchType). 9 = Sale, 2 = Purchase and 13 = Purchase
# Order are confirmed in production code; all are configurable per instance.
VCH_TYPE_SALE = 9
VCH_TYPE_PURCHASE = 2
# Busy master types (Master1.MasterType): 2 = Account (ledger or party), 6 = Item.
MASTER_TYPE_ACCOUNT = 2
MASTER_TYPE_ITEM = 6

VOUCHER_ROOTS = {"sale": "Sale", "purchase": "Purchase"}
DATE_FORMAT = "%d-%m-%Y"

# Tags written for masters (builder) -> keep in sync with MASTER_READ_ALIASES.
MASTER_TAGS = {
    "account": {
        "root": "Account",
        "name": "Name", "print_name": "PrintName", "alias": "Alias",
        "parent_group": "ParentGroup",
        "address1": "Address1", "address2": "Address2",
        "address3": "Address3", "address4": "Address4",
        "state": "StateName", "pincode": "PINCode", "gstin": "GSTNo", "pan": "ITPAN",
        "mobile": "Mobile", "email": "Email",
    },
    "item": {
        "root": "Item",
        "name": "Name", "print_name": "PrintName", "alias": "Alias",
        "parent_group": "ParentGroup", "unit": "MainUnit", "hsn": "HSNCode",
        "sale_price": "SalePrice", "purchase_price": "PurchasePrice", "mrp": "MRP",
    },
}

# Aliases accepted when reading Busy XML (lower-case).
READ_ALIASES = {
    "name": ("name",),
    "print_name": ("printname",),
    "alias": ("alias",),
    "parent_group": ("parentgroup", "parentgrp", "parentgroupname", "group", "groupname"),
    "address1": ("address1", "add1"),
    "address2": ("address2", "add2"),
    "address3": ("address3", "add3"),
    "address4": ("address4", "add4"),
    "state": ("statename", "state"),
    "pincode": ("pincode", "pin"),
    "gstin": ("gstno", "gstin", "gstinno"),
    "pan": ("itpan", "pan", "panno"),
    "mobile": ("mobile", "mobileno", "phone", "telno"),
    "email": ("email", "emailid"),
    "unit": ("mainunit", "mainunitname", "unitname", "unit"),
    "hsn": ("hsncode", "hsn", "hsnsaccode"),
    "sale_price": ("saleprice", "salesprice"),
    "purchase_price": ("purchaseprice", "purprice"),
    "mrp": ("mrp",),
    # vouchers
    "series": ("vchseriesname", "seriesname"),
    "date": ("date", "vchdate"),
    "vch_type": ("vchtype",),
    "vch_no": ("vchno", "vouchernumber"),
    "stpt_name": ("stptname", "saletype", "purchasetype"),
    "party": ("mastername1", "partyname", "accountname"),
    "material_centre": ("mastername2", "mcname", "materialcentre"),
    "narration": ("narration1", "narration", "remarks"),
}
LINE_ALIASES = {
    "sr_no": ("srno",),
    "item": ("itemname", "item"),
    "unit": ("unitname", "unit"),
    "qty": ("qty", "qtymainunit", "quantity"),
    "price": ("price", "rate"),
    "amount": ("amt", "amount"),
    "tax_percent": ("stpercent", "taxrate", "gstrate"),
    "tax_amount": ("stamount", "taxamount"),
}


# --------------------------------------------------------------- formatting
def fmt_date(value):
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.strftime(DATE_FORMAT)
    return str(value or "")


def parse_date(text):
    text = (text or "").strip()
    if not text:
        return None
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%b-%Y", "%d-%m-%y", "%d/%m/%y",
                "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:19] if "T" in text else text, fmt).date()
        except ValueError:
            continue
    return None


def fmt_num(value, digits=2):
    value = round(float(value or 0.0), digits)
    text = ("%." + str(digits) + "f") % value
    return text.rstrip("0").rstrip(".") if "." in text else text


def to_float(text):
    try:
        return float(str(text).replace(",", "").strip() or 0.0)
    except (TypeError, ValueError):
        return 0.0


def content_hash(text):
    """Stable hash of an XML document, insensitive to whitespace between tags."""
    norm = re.sub(r">\s+<", "><", (text or "").strip())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def _clean(value):
    if value is None or value is False:
        return ""
    text = str(value)
    # XML 1.0 forbids most control characters; Busy rejects the document.
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text).strip()


def _sub(parent, tag, value):
    el = ET.SubElement(parent, tag)
    el.text = _clean(value)
    return el


def _tostring(root):
    return ET.tostring(root, encoding="unicode")


# ------------------------------------------------------------------ builders
def build_master_xml(kind, values):
    """``kind`` is ``account`` or ``item``; ``values`` uses MASTER_TAGS keys.

    Empty values are left out, so a modify never blanks a field in Busy that
    Odoo simply does not hold.
    """
    tags = MASTER_TAGS[kind]
    root = ET.Element(tags["root"])
    for key, tag in tags.items():
        if key == "root":
            continue
        value = values.get(key)
        if value in (None, False, ""):
            continue
        if isinstance(value, float):
            value = fmt_num(value)
        _sub(root, tag, value)
    if root.find(tags["name"]) is None:
        raise ValueError("A Busy master needs a name.")
    return _tostring(root)


def build_voucher_xml(kind, values):
    """Build a Sale / Purchase voucher.

    ``values``: series, date, vch_type, vch_no, stpt_name, party,
    material_centre, narration and ``items`` (list of dicts with item, unit,
    qty, price, amount, tax_percent, tax_amount).
    """
    if not values.get("items"):
        raise ValueError("A Busy voucher needs at least one item line.")
    if not values.get("party"):
        raise ValueError("A Busy voucher needs a party.")
    root = ET.Element(VOUCHER_ROOTS[kind])
    _sub(root, "VchSeriesName", values.get("series") or "Main")
    _sub(root, "Date", fmt_date(values.get("date")))
    _sub(root, "VchType", int(values["vch_type"]))
    if values.get("vch_no"):
        _sub(root, "VchNo", values["vch_no"])
    if values.get("stpt_name"):
        _sub(root, "STPTName", values["stpt_name"])
    _sub(root, "MasterName1", values["party"])
    if values.get("material_centre"):
        _sub(root, "MasterName2", values["material_centre"])
    if values.get("narration"):
        _sub(root, "Narration1", values["narration"][:250])
    entries = ET.SubElement(root, "ItemEntries")
    for n, line in enumerate(values["items"], start=1):
        detail = ET.SubElement(entries, "ItemDetail")
        qty = float(line.get("qty") or 0.0)
        _sub(detail, "SrNo", n)
        _sub(detail, "ItemName", line["item"])
        if line.get("unit"):
            _sub(detail, "UnitName", line["unit"])
        _sub(detail, "Qty", fmt_num(qty, 4))
        _sub(detail, "QtyMainUnit", fmt_num(qty, 4))
        _sub(detail, "QtyAltUnit", fmt_num(qty, 4))
        _sub(detail, "Price", fmt_num(line.get("price"), 4))
        _sub(detail, "Amt", fmt_num(line.get("amount")))
        _sub(detail, "STAmount", fmt_num(line.get("tax_amount")))
        _sub(detail, "STPercent", fmt_num(line.get("tax_percent")))
        _sub(detail, "TaxBeforeSurcharge", fmt_num(line.get("tax_amount")))
        if values.get("material_centre"):
            _sub(detail, "MC", values["material_centre"])
    return _tostring(root)


# ------------------------------------------------------------------- readers
def parse_root(xml_text):
    if not xml_text or not str(xml_text).strip():
        raise ValueError("Empty XML from Busy.")
    text = str(xml_text).strip()
    text = re.sub(r"^<\?xml[^>]*\?>", "", text).strip()
    try:
        return ET.fromstring(text)
    except ET.ParseError as e:
        raise ValueError("Busy returned XML that cannot be read: %s" % e) from e


def _leaf_index(element, skip=()):
    """First text of each tag (lower-case) under ``element``, depth-first,
    not descending into ``skip`` containers."""
    index = {}

    def walk(el):
        for child in el:
            tag = child.tag.split("}")[-1].lower()
            if tag in skip:
                continue
            if len(child):
                walk(child)
            elif tag not in index and (child.text or "").strip():
                index[tag] = child.text.strip()
    walk(element)
    return index


def _pick(index, aliases):
    for alias in aliases:
        if alias in index:
            return index[alias]
    return ""


def parse_master(xml_text):
    root = parse_root(xml_text)
    index = _leaf_index(root)
    data = {key: _pick(index, READ_ALIASES[key]) for key in (
        "name", "print_name", "alias", "parent_group", "address1", "address2", "address3",
        "address4", "state", "pincode", "gstin", "pan", "mobile", "email", "unit", "hsn",
        "sale_price", "purchase_price", "mrp")}
    data["root"] = root.tag.split("}")[-1]
    for key in ("sale_price", "purchase_price", "mrp"):
        data[key] = to_float(data[key]) if data[key] else 0.0
    return data


def parse_voucher(xml_text):
    root = parse_root(xml_text)
    index = _leaf_index(root, skip=("itementries", "pendingorders", "billsundries",
                                    "billsundrydetails", "accentries", "billrefs"))
    data = {key: _pick(index, READ_ALIASES[key]) for key in (
        "series", "date", "vch_type", "vch_no", "stpt_name", "party", "material_centre",
        "narration")}
    data["root"] = root.tag.split("}")[-1]
    data["date"] = parse_date(data["date"])
    data["vch_type"] = int(to_float(data["vch_type"])) if data["vch_type"] else 0
    items = []
    for detail in root.iter():
        if detail.tag.split("}")[-1].lower() != "itemdetail":
            continue
        line_index = _leaf_index(detail)
        line = {key: _pick(line_index, aliases) for key, aliases in LINE_ALIASES.items()}
        if not line["item"]:
            continue
        for key in ("qty", "price", "amount", "tax_percent", "tax_amount"):
            line[key] = to_float(line[key])
        if not line["amount"] and line["qty"] and line["price"]:
            line["amount"] = round(line["qty"] * line["price"], 2)
        if not line["price"] and line["qty"]:
            line["price"] = round(line["amount"] / line["qty"], 4)
        items.append(line)
    data["items"] = items
    return data
