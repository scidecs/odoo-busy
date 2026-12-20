# Busy agent

`busy_agent.py` runs on the Windows PC where BUSY is installed. It calls Busy's integration
component (COM) locally and makes outbound HTTPS requests to Odoo. It holds no accounting
logic: Odoo builds and reads all the XML.

## Requirements

- Windows with the BUSY client installed (Busy 21: component `Busy2L21.CFixedInterface`).
  Busy's Standard edition or higher.
- **32-bit** Python 3.10 or newer, because Busy's COM server is 32-bit:
  `py -3-32 -m pip install pywin32`
- Outbound HTTPS from this PC to Odoo.
- The agent token of the Odoo connection (Busy › Connections › the connection).

## Run

Access edition (data folder on this PC or a share):

```bat
py -3-32 busy_agent.py --odoo-url https://your-odoo.example.com --token YOUR_TOKEN ^
  --busy-path "C:\Busy" --data-path "C:\Busy\DATA" --company Comp0001 --fy 2026
```

SQL Server (client-server) edition:

```bat
py -3-32 busy_agent.py --odoo-url https://your-odoo.example.com --token YOUR_TOKEN ^
  --busy-path "C:\Busy" --server SQLHOST --sql-user sa --sql-password ... ^
  --company Comp0001 --fy 2026
```

Every option can come from an environment variable instead: `ODOO_URL`, `BUSY_AGENT_TOKEN`,
`BUSY_PROG_ID`, `BUSY_PATH`, `BUSY_DATA_PATH`, `BUSY_SQL_SERVER`, `BUSY_SQL_USER`,
`BUSY_SQL_PASSWORD`, `BUSY_COMPANY`, `BUSY_FY`, `BUSY_AGENT_STATE`. Prefer environment
variables or a protected service configuration over a visible token argument. Never commit a
token.

`--once` runs a single cycle (useful to test). `--prog-id` selects another Busy release's
component.

## What a cycle does

1. **Heartbeat**: tells Odoo the agent is alive and receives what to read.
2. **Deliver**: leases queued Odoo changes, saves them in Busy (`AddMasterFromXML`,
   `ModifyMasterFromXMLByCode`, `AddVchFromXML`, `ModifyVchFromXMLByCode`, `DeleteVchByCode`)
   and acknowledges each one with Busy's code, voucher number and XML.
3. **Probe** (on request): uploads Busy's own XML for the latest party, item, sale and
   purchase to the connection's Format check tab.
4. **Scan**: reads `Master1` and `Tran1` through `GetRecordset`, fingerprints each row and
   sends Busy's XML (`GetMasterXML`, `GetVchXML`) only for new or changed records. Fingerprints
   are kept in `busy_agent_state.json`, so a restart does not resend everything.

The company is opened at the start of each cycle and closed at the end.

## Run as a Windows service

With [NSSM](https://nssm.cc):

```bat
nssm install OdooBusyAgent "C:\Python311-32\python.exe" "C:\OdooBusy\busy_agent.py"
nssm set OdooBusyAgent AppDirectory "C:\OdooBusy"
nssm set OdooBusyAgent AppEnvironmentExtra ODOO_URL=https://your-odoo.example.com BUSY_AGENT_TOKEN=... BUSY_COMPANY=Comp0001 BUSY_FY=2026
nssm start OdooBusyAgent
```

Run it under an account that can open the Busy company, and set it to restart on failure.

## Tests

`python3 -m unittest discover -s agent` runs the agent against a fake Busy and a fake Odoo, on
any OS.
