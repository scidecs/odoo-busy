# Odoo Busy Integration

A free, two-way connector between **BUSY Accounting Software** (Busy Infotech, busy.in) and
**Odoo 18, 19 and 20**, Community or Enterprise. Published by [Scidecs](https://www.scidecs.com)
under LGPL-3.

- `busy_integration/`: the Odoo module
- `agent/`: the agent that runs on the Windows PC where Busy is installed
- `scripts/test_all.sh`: runs the module's tests on Odoo 18, 19 and 20

## How it works

```
Odoo  ◄── HTTPS, started by the agent ──  busy_agent.py (Windows PC with Busy)  ── COM ──  BUSY
```

Busy has no public REST API. It does register an integration component with its client
(`Busy2L21.CFixedInterface` for Busy 21) that saves masters and vouchers from XML through Busy's
own engine and returns Busy's XML for existing records. The agent calls that component locally.
Odoo builds and reads all the XML, keeps a durable outbound queue and an identity map (Odoo
record ↔ Busy `Code` / `VchCode`), and suppresses echoes.

| Record | Odoo | Busy | Default direction |
|---|---|---|---|
| Ledgers | `account.account` | Account master (non-party groups) | Busy → Odoo |
| Parties | `res.partner` (customers and vendors) | Account master under Sundry Debtors / Creditors | both |
| Items | `product.product` | Item master | both |
| Sales invoices | `account.move` `out_invoice` | Sale voucher (VchType 9) | Odoo → Busy |
| Purchase bills | `account.move` `in_invoice` | Purchase voucher (VchType 2) | Odoo → Busy |

Lifecycle of an Odoo invoice: post → Busy add (or modify when already linked); reset to draft,
cancel or delete → Busy delete; post again → Busy add. Busy vouchers reach Odoo as draft
invoices and bills unless **Post invoices read from Busy** is set. A Busy change to an invoice
that is already posted in Odoo is logged, not applied.

GST: the Busy sale/purchase type (`STPTName`) is the local type when the partner's state (or
Odoo's place of supply, with the Indian localisation) equals the company's state, and the
inter-state type otherwise. Each line carries its GST rate (`STPercent`) and amount
(`STAmount`). Inbound, the rate is matched to an Odoo tax of the same total rate, preferring an
IGST tax for inter-state types.

## Install

1. Put `busy_integration` on the Odoo addons path, update the apps list and install
   **Odoo Busy Integration**. It depends only on `account`, `product`, `uom` and `mail`.
2. **Busy › Connect to Busy**: choose where your data starts (Busy, Odoo or both), and the
   directions for sales and purchases. The connection and its agent token are created.
3. Set up the agent on the Busy PC (see [agent/README.md](agent/README.md)) and start it.
4. On the connection, open **Format check**. The agent uploads Busy's own XML for the latest
   party, item, sale and purchase. Compare the tags with what Odoo sends (Queue › an item ›
   *XML sent to Busy*) before going live.
5. **Send masters to Busy** for a first load from Odoo, or let the agent read Busy's masters.

### Busy settings on the connection

- Voucher series (`Main`), material centre (`Main Store`)
- Local and inter-state sale and purchase types (`L/GST-ItemWise`, `I/GST-ItemWise`)
- Debtor and creditor groups that make an account a customer or a vendor
- Item group for new items, and an item for invoice lines without a product
- Busy type codes (developer mode): sale 9, purchase 2, account master 2, item master 6

## Tests

```bash
PY19=/path/to/odoo19/python scripts/test_all.sh            # Community, 18 19 20
ENTERPRISE=1 PY19=/path/to/odoo19/python scripts/test_all.sh  # with account_accountant
python3 -m unittest discover -s agent                       # agent, with a fake Busy
```

Results for 1.0.0 (2026-12-20): 25 module tests pass on Odoo 18, 19 and 20, Community and with
Enterprise `account_accountant` (Odoo 20's test runner also counts two of its own suites). The 4
agent tests pass.

## Known limits

- **Not yet run against a live Busy install.** The voucher XML follows tags that production
  Busy integrations send (`VchSeriesName`, `Date`, `VchType`, `VchNo`, `STPTName`,
  `MasterName1/2`, `ItemEntries/ItemDetail`). The **master** tags (`Account`/`Item`, `Name`,
  `ParentGroup`, `GSTNo`, `MainUnit`, `HSNCode`…) and the COM signatures for masters are
  modelled, not confirmed. They live in `MASTER_TAGS` (`busy_integration/services/busy_xml.py`)
  and `BusyClient` (`agent/busy_agent.py`). Run the Format check and one sale end-to-end on a
  copy of a Busy 21 company before any production use.
- Version 1.0 has no credit/debit notes, receipts and payments, journals, stock transfers,
  opening balances, bill-by-bill references, IRN or E-Way Bill.
- Deletions in Busy are not mirrored into Odoo.
- Busy's COM server is 32-bit. The agent needs 32-bit Python with pywin32.

## Usage reporting and update alerts

From 1.1.0 the app reports once a day to Scidecs, and after install, upgrade or a change of the
alert contact, so it can show update and critical-fix alerts in *Busy > Updates & Alerts*.
From 1.1.1 each administrator also gets one to-do per new version, removed after the upgrade.
From 1.1.2, after an install or upgrade from Apps, an administrator is asked once for an email
or phone number for these alerts. *Skip* sends no contact details; the daily report above still
runs unless it is turned off.

Sent: an install ID (a hash of the database UUID), the Odoo address (`web.base.url`), the Odoo
company names and the main company's country, Odoo and app versions and edition, the number of
companies and internal users, the number of Busy connections with their state and agent version, links and queue counts, and the alert contact name, email and phone
only if someone entered them.

Never sent: accounting, customer, product or stock data, Busy company names, agent tokens or passwords.

Choose *Off* on that screen to stop it; nothing is then sent and no alerts are shown. A failed
request never affects the app. The code is in `busy_integration/models/scidecs_usage.py`.

## Support

Scidecs: [www.scidecs.com/odoo-busy-integration](https://www.scidecs.com/odoo-busy-integration),
[www.scidecs.com/contact](https://www.scidecs.com/contact?source=github-busy), WhatsApp +91 80951 95951,
hello@scidecs.com. Inside Odoo, the connection form and the set-up wizard carry a "Need help?" link.

BUSY is a trademark of Busy Infotech Pvt. Ltd. Odoo is a trademark of Odoo S.A. This connector
is independently developed by Scidecs.
