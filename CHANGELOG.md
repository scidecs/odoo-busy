# Changelog

## 1.1.2 (December 2026)

- New store page that describes every feature, the Windows agent and the limits, including that the
  connector has not yet been run against a real Busy company.
- Clearer labels on the connection, queue, links and sync log screens: Type, Status, Connection,
  Agent last seen, Agent cycle (seconds). Queue items now show their record as the title, and the
  Odoo model and record ID fields appear only in developer mode.
- Wider Record and Type columns in the queue and the sync log, and a coloured status.
- The set-up wizard says what happens when the voucher start date is left empty.
- After an install or upgrade from Apps, an administrator is asked once for an email or phone number
  for update alerts. *Skip* sends no contact details and the question is not asked again. The daily
  usage report is separate and can be turned off in Busy > Updates & Alerts.

## 1.1.1 (24 December 2026)

- **Update to-do:** when a newer version or a critical fix is out, each administrator gets one to-do per
  version in Odoo's activity menu, with the download link and steps. It is removed after the upgrade.
  Turning off alerts in Busy > Updates & Alerts stops it.

## 1.1.0 (21 December 2026)

- **Updates & Alerts** (Busy > Updates & Alerts): shows when a newer version or a critical bug fix is
  waiting for this database. Register an email and phone / WhatsApp (optional) to be told about
  critical fixes.
- **Usage reporting:** to check for updates the app reports once a day to Scidecs: an install ID,
  the Odoo address, the Odoo company names and country, Odoo and app versions, user counts,
  the number of Busy connections with their state and agent version, links and queue counts, and the alert contact if entered. Never accounting, customer, product or stock data, Busy company names, agent tokens or passwords.
  Turn it off on the same screen.

## 1.0.0 (2026-12-20)

First release, for Odoo 18.0, 19.0 and 20.0 (Community and Enterprise).

- Connection per company with an onboarding wizard, an agent token and per-type directions
  (Odoo → Busy, Busy → Odoo, both, off) for ledgers, parties, items, sales invoices and
  purchase bills.
- Odoo → Busy: parties, items and ledgers as Busy masters; posted sales invoices and purchase
  bills as Busy Sale/Purchase vouchers with GST rate and amount per line and local or
  inter-state sale/purchase type. Cancelling or resetting an invoice deletes the voucher in
  Busy.
- Busy → Odoo: masters and vouchers read by the agent, applied as partners, products, accounts
  and draft invoices/bills with matching GST taxes.
- Durable outbound queue with leases, retries and one delivery in flight per record. Identity
  map to Busy `Code` / `VchCode`. Skips identical payloads and suppresses echoes in both
  directions.
- Format check: the agent uploads Busy's own XML for one party, item, sale and purchase.
- **Re-read Busy** makes the agent send every Busy record again (unchanged ones are skipped).
- Windows agent (`agent/busy_agent.py`) for Busy's COM component, Access and SQL Server
  editions, with local state so a restart does not resend everything.
- "Need help? Free consultation" links on the connection form and in the set-up wizard. The store
  page uses only mailto: links, the WhatsApp number as text and a QR code, because Odoo Apps strips
  other external links.
- Daily clean-up of finished queue items and logs older than 90 days.
