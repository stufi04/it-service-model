# Backend Challenge – IT Service Model

## Context
Our customers are IT organizations. Each of them uses several tools to track incidents and assets, and none of those tools gives a single, consistent picture of **which services exist, what they run on, who owns them and what is failing**.

Your job is to build the backend that creates that picture: a **service model**, built from the files they send us.

## Input
The `data/` folder contains exports from **two customers**. Each customer sent four files coming from different tools, in different formats.

Treat the data as real customer data: it is not clean, and we have not checked it for you.

### What's in the files
Each customer folder can contain these files:

| File                         | Format | What it contains                                                                                                                                                                                                                                                         |
| ---------------------------- | ------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `cmdb_assets.csv`            | CSV    | The customer's **inventory of configuration items (CIs)**: servers, databases, network devices, storage, message brokers. For each CI: its name and FQDN, type, environment, the **service** it supports, the **team** that owns it and the other CIs it **depends on**. |
| `team_alpha_incidents.csv`   | CSV    | **Incidents** from the "alpha" tool: when it was opened and resolved, priority, status, the **host** affected, the service, a summary, the resolution and the assigned team.                                                                                             |
| `team_beta_tickets.json`     | JSON   | **Tickets** from the "beta" tracker: dates, severity, state, title, details, team, resolution note and a list of **affected CIs**. A ticket can affect more than one CI.                                                                                                 |
| `legacy_helpdesk_export.csv` | CSV    | **Tickets** from an older helpdesk tool still used by some teams: ticket number, date, affected machine, description, status and priority.                                                                                                                               |

Customer-specific notes (time zones, differences between customers) are in `data/README.md`.

### How the files relate
Conceptually, all files describe the same IT landscape of one customer:

```mermaid
flowchart LR
    Team -- owns --> CI["Configuration Item"]
    CI -- supports --> Service
    CI -- depends on --> CI
    Ticket -- affects --> CI
    Team -- works on --> Ticket
```

- The **CMDB** describes *what exists*: services, CIs, teams and dependencies.
- The three **ticket sources** describe *what happened*: each ticket refers to one or more CIs, usually by host name.
- Each tool was exported independently: **they don't share identifiers** and each one has its own conventions (field names, scales, formats).
- Customers are independent of each other.

## What to build
The challenge has two parts. Part 2 builds on top of Part 1.

### Part 1 – Build the service model
Ingest the customers' files and build a **service model**: services, configuration items (CIs), teams, tickets and how they relate. Persist it in the database of your choice.

This model is the foundation for Part 2, so it must be **trustworthy**: someone relying on it should get correct answers. The data is not clean. Deciding what "correct" means and how you get there is part of the challenge.

Minimal constraints:
1. A **backend service**; files are **ingested through its HTTP API**.
2. The service model is **persisted** in a database of your choice.
3. It is **multi-tenant**: data from different customers must never mix.
4. It **runs locally** with one command (e.g. `docker compose up`), including anything it depends on.

### Part 2 – AI Assistant

Build an endpoint that takes a new incident description for a tenant and returns:

- the most similar past tickets from that same tenant, and
- a suggested resolution based on those tickets, listing the ticket IDs it draws on.

If the endpoint has no confident suggestion, it should say so instead of guessing.
You can use any embedding model and LLM, including local ones.

### Out of scope
- User authentication and authorization (tenant identification is in scope).
- Any UI.
- Cloud deployment.

## Tech choices
Use the language, framework, database and tools you are most productive with. We care about **why** you chose them, not which ones.

## Deliverables
1. A **git repository** (link or zip). We read the commit history, so commit as you normally would.
2. A **README** with:
   - How to run it and how to try it (e.g. example requests).
   - Architecture overview with a diagram.
   - Main **design decisions and trade-offs**: what you chose, what you discarded and why.
   - **Data problems** you found and how you handle each one.
   - **How you verified** that the result is correct (tests, checks, manual inspection…).
   - **Use of AI assistants**: what you used them for, and how you checked their output.
   - What you **did not do** and what you would do next with more time.

## Time and scope
You have **up to one week** from the moment you receive this challenge. We estimate **around 4–6 hours** of work; please don't go much beyond that.

It is not expected that everything is perfect. **Prioritize**, and tell us what you left out and why: that is as valuable to us as the code.

If something is unclear, you can ask us, or make a reasonable assumption and write it down in the README.