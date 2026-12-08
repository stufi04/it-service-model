# Input data

Exports from two customers (tenants). Each folder contains the files that customer sent us.

| Tenant     | Files                                                | Notes from the customer                                                                 |
| ---------- | ---------------------------------------------------- | --------------------------------------------------------------------------------------- |
| `tenant-a` | alpha incidents, beta tickets, CMDB, legacy helpdesk | Local timestamps are in `Europe/Berlin`.                                                |
| `tenant-b` | alpha incidents, beta tickets, CMDB, legacy helpdesk | Local timestamps are in `America/New_York`. Their alpha tool uses its own column names. |

File descriptions and how they relate: see `CHALLENGE.md`.

File-level details:
- `team_alpha_incidents.csv` – priority `P1`..`P4`.
- `team_beta_tickets.json` – timestamps in epoch milliseconds (UTC). Severity `1`..`5`.
- `cmdb_assets.csv` – `depends_on` is `;`-separated.

All data is synthetic.
