# DESIGN NOTES

### Approach

For this exercise, I decided to:
- analyze the challenge by gathering my assumptions/considerations/design decisions/data exploration. Only then verify with Claude Code. That is to avoid adding bias to my thinking from the start. I have used it only after that to verify my choices and build on top by adding things I might have missed, as well as to correct mistakes.
- for building, I will rely largely on Claude Code. This will allow me to fit within the suggested timeframe while also mimic a real-life work environment. It will work from instructions + the design notes here. I will review each piece of code manually, but to ensure proper guardrailing I will also add tests and CI that runs them on PR open.

## Part 1 - Building the model

Everything in this part is written before implementation began.

### Assumptions

1. For now, it is assumed that each customer provides the same 4 files. Clearly in a real-world scenario that would not be the case. We will design with extensibility in mind.
   - Extending to more companies - It is reasonable to expect each file is a standard export from a given system. For example, once we support a Jira or Sentry export, we can use it across new companies that provide us the same. (These might still have variations depending on each company's configurations or versions of the tool, but this should be addressed similarly to the next point below)
   - Extending to more systems - We will architect the solution in such a way that adding a new system should be as easy as adding a new mapper, mapping from the new external system to our consistent internal model.

2. I assume for each internal model, we should store the original external system id. That is to preserve the connections in case we need to refer back to something.

### Considerations

1. What happens if a CI/service changes its name after a while? Legacy data would still have entries with the old name, while newer data would have the new name. How do we establish it is the same object? I think we could introduce an alias entity to help with that. An alternative is to keep the aliases directly on each model but that makes it less usable I think e.g. once we want to query or get extra data on an alias (for example, is it deprecated).

2. Envs/teams/services will all be entities. We could have decided to keep env a string in the CI table as we don't currently know much about an environment other than its name (prod/staging). However, in the domain this is something meaningful so it should be represented as object. I can imagine a future where we collect further information about it, e.g. description, hosting info, etc. Finally, if we just used strings it would be harder to pin variations/typos to the same thing - e.g. prod and production should clearly be the same. We can have them as aliases of the same object.

3. We should have consistent data model in our internal systems. Different conventions from external systems should map to our internal model. We can convert all these back to other formats at the boundaries as required. The data explorations part will deep dive into the specific considerations.
   When we think of our consistent internal model, we should not only match it to the currently available systems (alpha/beta/legacy, in this case), but also think from first principles. That is because we don't want to overfit it to these currently available systems. Maybe in the future, we will extend to 50 more systems. The model should be able to achieve mappings for these without a major redo each time. This, of course, requires more knowledge of the domain and deeper planning, so I'd leave it out of scope for this exercise. That is, currently, the model will be determined by the needs of the systems we have available.

4. What happens to a bad data point during ingestion? My gut is we should keep it available somewhere, but not directly map it. After discussing with Claude, I got further convinced we should keep the raw data even for mapped rows for referencing and full auditability, e.g. we might want to fix something or double check something. So we could add a raw records table. This could also be a good home for records we couldn't map.

5. Multi tenants. I haven't professionally worked in such an environment, as I have mostly been in B2C companies rather than B2B. I understand the need for isolation and realize there are different ways to achieve it, e.g. keeping tenant_id on each row, or using separate schemas altogether. I'd go for the latter as it offers a better level of isolation. The tenant_id per row seems error-prone as we can easily miss this in a query. I do not know the details of implementing and supporting the multiple schemas, but Claude Code will help with that and it's a good learning experience for me.

### Stack decisions

I will work with the following stack:
- Python for the service implementation. It is the language I am most comfortable with, but also it fits well for building ETLs and solutions that will use AI.
- FastAPI for the API. It is becoming a de facto standard with multiple benefits over Flask, e.g. better handling of concurrent requests, input validation via Pydantic, OpenApi spec, dependency injection out-of-the-box
- PostgreSQL, as our entities fit well for a SQL type of DB. There are clear relations between multiple types of objects. For now, I will not use an ORM, but that is something we could add in the future depending on the type of queries we might want to do.
- pytest for writing unit tests, I prefer it as my testing framework of choice due to less boilerplate than unittest and the ability to configure reusable fixtures
- stacking for PR management. I like this makes it easier to work on multiple things at once. Also the PR history becomes a clear log of how the features evolved.

### Data exploration

Decisions on the internal model representation. 

| Data type      | Alpha    | Beta   | Legacy      | Comment                                                                                                                                                 | Internal model decision | Justification |
| -------------- | -------- | ------ | ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------- | ------------------------------------ |
| Prioritization | P1 to P4 according to README, a couple P0 outlies| Severity: 1 to 5 | Critical, High, Medium, Low in German | P notation is standard. Pure numbers is unclear in terms of direction (convention is lower number is higher severity but we cannot be sure). Furthermore, severity and priority could be different things but since there is only one number provided in each, we will assume that higher severity automatically infers higher priority. Two of the scales only have 4 values, the other has 5.   | Use P1 to P4 internally                  | This is a standard convention for prioritisation. Pure numbers are more natural for sort/order but it is unclear if we need to support sort/oder. What is worse, we might cause bugs in the future when people get confused about which way the scale goes. In terms of mapping, we will map the 4 values directly. We will assume the convention is kept (1 means highest priority), although we cannot confirm from the distribution. In the real world, we need to check with the provider of the data. We cannot deterministically resolve without customer input. For the 5th value, we will merge it with the lowest priority column.         |
 | Status        | Open, In Progress, Closed, Resolved | new, done, working | German equivalents | A clear mapping between these emerges, although we don't truly know if the data contains all possible values. Currently, this is only inferred, best to check directly at the source. | Open, In Progress, Closed, Resolved | I think having closed separate to done is useful for cases like tickets that were non-issues. Two out of three systems have the same model which supports that this is better. We will map done from beta to resolved. |
  | Affected CI  | Single given by name  | Multiple given by FQDN. Case insensitive. | Single given by either. Varying formats (e.g. dash vs underscore vs missing) | Need to be careful with the mappings due to the different formatting | Support many-to-many relation. | This ensures all systems can map cleanly. |
| Timestamps | opened at and resolved at in standard format (without a T) | createdEpochMs and resolvedEpochMs in epoch time | single date given, not immediately clear what it refers to, but a reasonable assumption is opened at (could be confirmed with the source) | | opened at and resolved at in UTC standard format | This is an ISO 8601 standard, and standard for SQL. It allows better readability to a human than epoch timestamps. We should still convert each row to UTC. This gives us a consistent approach. We can convert back to required timezone at the boundaries. Currently, it is assumed timezones are per tenant based on the description in the data README.|
| Responsible entity | provided as group | provided as team | not provided | This seems like information we can infer from our model by matching the CIs to the team. However, there could be situations where different CIs are affected belonging to different teams. Or a situation where for some reason the incident was assigned to a different team. | We should record the team as given here in a field called assigned_team (this is the source truth from our data). Particularly relevant for system beta, which is the one that support multiple CIs affected. If nothing is provided, we keep this field empty. For now we don't seem to need it, but we could always add a responsible_team field which automatically infers, e.g. useful for the legacy system. If there is an assigned override, it will always be preferred. | Infer and override sounds like a typical approach for such data, giving us good flexibility and correctness. Inferring is left out of scope currently.|
| Affected business function | provided as free text, doesn't always match the ones in CMDB | not provided | not provided | Again, this seems like information we could infer. Due to that, plus it not being available in most systems, plus it not being reliable in system alpha due to the free text, I think we can completely ignore this field and skip it in our model | Skip, as discussed | This could be a useful field for some analysis but it could be inferred and calculated in the systems that does this analysis. For now, it is redundant data here and there is no clear usecase that requires its precomputation. If in the future we realize it is better to pre-compute for faster access, we could always add it via migration. |
| Incident info | Two fields available with different naming across tenatns| Title, summary and resolution note available | Description and observation available | One field seems consistent among the three, although what is called description in Alpha is a closer match to title in Beta. Resolution note available in two systems. Observation available in one. | We can keep three fields (title, full description, closing note) | I think that gives the fuller picture and other systems might map to the three as well. Only title will be required, as it is safe to assume it will always be provided, as seen in these 3 cases. It will be mapped from the only consistently available field. Störung prefix will be stripped. Language is also important - closing note preferred over resolution note to account for the different statuses we adopted (closed and resolved). In the legacy system it is not clear what observation should map to. Could be used for closing note but that is just a guess. I'd check at the source for more context, but for now since it is always null anyways I'd just skip mapping it. |
| Channel | available only for tenant-b| missing | missing | None | record as channel | Although most sources do not provide it, it could be valuable for some analysis, so let's record where we do have it. |

### Data model

Based on all of the above, I propose the data model below. Note, this diagram is PER TENANT.
Some further decisions I took while working it out:
- in the incident table, i will keep also the raw values for some of the mappings we are unsure about (e.g. priority); this will allow us to easily query and replace them later if it turned out we made a mistake (e.g. find all P0s that came from system alpha and change them to P1)
- for models where relevant we will have the typical created_at, updated_at, deleted_at as it is standard to give us useful information; soft deletes are preferable to hard deletes for auditability (of course, we might need to consider things like GDPR, in that case we might need to support proper delete)


```mermaid
erDiagram
    UPLOAD ||--o{ RAW_RECORD : contains
    RAW_RECORD ||--o| INCIDENT : "is source of"
    RAW_RECORD ||--o| CI : "is source of"
    ENVIRONMENT ||--o{ CI : contains
    SERVICE ||--o{ CI : "supported by"
    TEAM ||--o{ CI : owns
    TEAM ||--o{ INCIDENT : "assigned to"
    INCIDENT ||--o{ INCIDENT_CI : affects
    CI |o--o{ INCIDENT_CI : "affected by"
    CI ||--o{ CI_DEPENDENCY : "depends on"
    CI |o--o{ CI_DEPENDENCY : "is dependency of"
    CI ||--o{ ALIAS : "known as"
    SERVICE ||--o{ ALIAS : "known as"
    TEAM ||--o{ ALIAS : "known as"
    ENVIRONMENT ||--o{ ALIAS : "known as"

    UPLOAD {
        bigint id PK
        text source_system "alpha | beta | legacy | cmdb"
        text filename "original name of the uploaded file"
        text content_hash UK "sha256 of the file, detects re-uploads"
        text status "received | processing | completed | failed"
        text error "nullable, why the whole file failed"
        timestamptz created_at "UTC"
        timestamptz completed_at "UTC, nullable"
    }

    RAW_RECORD {
        bigint id PK
        text type "e.g. CI / incident"
        bigint upload_id FK "which file upload it came from"
        int row_number "position in the original file"
        jsonb payload "the row exactly as received"
        text status "ok | flagged | rejected"
        text reason "why flagged or rejected"
    }

    INCIDENT {
        bigint id PK
        bigint raw_record_id FK
        text source "alpha | beta | legacy"
        text external_id "e.g. INC-1001, BT-2001, HD-5038"
        text title
        text description "nullable"
        text closing_note "nullable"
        text status "open | in_progress | resolved | closed"
        text status_raw
        int priority "P0-P4"
        text priority_raw
        bigint assigned_team_id FK "nullable"
        text channel "nullable"
        timestamptz created_at "UTC"
        timestamptz updated_at "UTC"
        timestamptz closed_at "UTC, nullable"
        timestamptz deleted_at "UTC, nullable"
    }

    CI {
        bigint id PK
        bigint raw_record_id FK "CMDB row it was last built from"
        text external_id UK "CMDB ci_id, e.g. CI-0001"
        text name UK "e.g. srv-db01"
        text fqdn UK "nullable, e.g. srv-db01.corp.alpha-example.test"
        text type "e.g. database | app_server | network | message_queue"
        bigint env_id FK
        bigint service_id FK
        bigint team_id FK "owning team"
        timestamptz created_at "UTC"
        timestamptz updated_at "UTC"
        timestamptz deleted_at "UTC, nullable"
    }

    ENVIRONMENT {
        bigint id PK
        text name UK "prod | staging | dev"
        timestamptz created_at "UTC"
        timestamptz updated_at "UTC"
        timestamptz deleted_at "UTC, nullable"
    }

    SERVICE {
        bigint id PK
        text name UK "e.g. Order Management"
        timestamptz created_at "UTC"
        timestamptz updated_at "UTC"
        timestamptz deleted_at "UTC, nullable"
    }

    TEAM {
        bigint id PK
        text name UK "e.g. db-team"
        timestamptz created_at "UTC"
        timestamptz updated_at "UTC"
        timestamptz deleted_at "UTC, nullable"
    }

    INCIDENT_CI {
        bigint id PK
        bigint incident_id FK
        bigint ci_id FK "nullable, empty when the host could not be resolved"
        text host_raw "host as written in the ticket, e.g. Srv-01"
        text match_method "exact | alias | normalized | unresolved"
        timestamptz created_at "UTC"
    }

    CI_DEPENDENCY {
        bigint id PK
        bigint ci_id FK "the CI that depends on another"
        bigint depends_on_ci_id FK "nullable, empty when the target is not in the CMDB"
        text depends_on_raw "target as written in the CMDB, e.g. srv-db99"
        timestamptz created_at "UTC"
    }

    ALIAS {
        bigint id PK
        text entity_type "ci | service | team | environment"
        bigint entity_id "id in the table named by entity_type"
        text alias "normalized alternative name, e.g. srv-01"
        text origin "cmdb | inferred | manual"
        timestamptz created_at "UTC"
        timestamptz updated_at "UTC"
        timestamptz deleted_at "UTC, nullable"
    }
```

### API

The task asks that we implement the upload via an API. I assume that is because we provide this API directly to our customers. For this reason, we will expose the endpoints below.

#### `POST /tenants`

Creates a new tenant.

Request body (JSON):

```json
{
  "slug": "tenant-a",
  "name": "Tenant A",
  "timezone": "Europe/Berlin"
}
```

This will create a new tenant by inserting it into a top-level table. Then will create the schema for it and all the tables it needs. We will use Alembic for migrations. This endpoint would be available only to admin users, but authentication and authorization are out of scope, so we don't need to worry about it now.

#### `POST /tenants/{slug}/upload`

Ingests one export file for the tenant.

Request body (`multipart/form-data`):

| Field           | Type   | Description                              |
| --------------- | ------ | ---------------------------------------- |
| `file`          | file   | the export file                          |
| `source_system` | string | `cmdb` \| `alpha` \| `beta` \| `legacy`  |

Example:

```bash
curl -X POST http://localhost:8000/tenants/tenant-a/upload \
  -F "source_system=legacy" \
  -F "file=@data/tenant-a/legacy_helpdesk_export.csv"
```

This will ingest a file and populated the tables accordingly. In a real system, we'd authenticate the user, and we'd resolve the tenant they belong to from the JWT token. We'd only allow this operation if the user is allowed to upload to this tenant. This is out of scope currently. 

I assume a real system would also need varying types of GETs exposed, but we can leave this out of scope. For the sake of this exercise, we can check the DB directly.

## Part 2 - AI Assistant

Note, unlike part 1, I didn't write this up before implementation so this mixes some decisions taken before and after. If I had more time, I would have taken the same approach as for part 1.

### Selected approach

`POST /tenants/{slug}/similar-incidents` takes a new incident description (and optionally the affected host) and returns the most similar past tickets, plus a suggested resolution citing the ticket ids it is based on, or says why it has none.

**Step 1: Retrieval with embeddings** (deterministic, no external calls)
- Embeddings are the standard approach for similarity between texts, and there are ready libraries in Python. The model (`all-MiniLM-L6-v2` via fastembed) runs locally and is baked into the Docker image, so search needs no API key or network.
- Vectors are stored in Postgres with pgvector, in each tenant's schema, so there is no separate vector database to run.
- Only tickets with a closing note are searched: without a resolution there is nothing to recommend.
- The embedded text is title + description, with hostnames replaced by `<host>`. Otherwise "High CPU on srv-db01" and "High CPU on srv-db07" would look different, when they are the same problem. Whether it's the same machine is handled separately (next point).
- If a host is given, it is resolved to a CI with the same rules as ingestion (name, FQDN, legacy variants). Tickets on the same CI get extra points, or less for the same CI type or service, as that gives more confidence the issue is related.
- Tickets are embedded when they are uploaded.
- The response always lists the top `limit` tickets with their similarity and score, so the user can see what was found even when there's no suggestion.

**Step 2: Should we suggest anything?** (deterministic)
- Of the top 3 tickets, only those with text similarity ≥ 0.40 count as close matches (the CI bonus doesn't count here, so a weak match can't pass on the bonus alone).
- A suggestion is made only if at least 2 close matches share the same resolution. Otherwise the response says why: `no_close_match`, `not_enough_matches` or `matches_disagree`.
- Without an LLM, the suggestion is that shared resolution as recorded, citing the tickets.

**Step 3: LLM as verifier and writer** (optional)
- Only called when step 2 found an agreement. It receives the new description and the agreeing tickets (id, title, resolution, CIs), and nothing else, to limit what it can mix in.
- It first judges whether those tickets really describe the same problem. If not, there is no suggestion (`llm_declined`). It can only make the answer more cautious, never suggest something step 2 didn't.
- If they do, it writes a short suggestion for the new incident based only on those tickets' fixes, and lists the ticket ids it used.
- Guardrails: strict JSON output; cited ids are validated (ids it wasn't given are dropped); the description is treated as data, not instructions; a short timeout; the call runs after the database transaction closes.
- If no API key is set, or the call fails (timeout, rate limit, error, unusable answer), the step 2 suggestion is returned, with a `fallback_reason` saying why.
- Currently Groq, as it has a free tier. The client works with any OpenAI-compatible API (xAI, OpenAI, a local Ollama) by changing settings, and other providers can be added behind the `ResolutionWriter` interface.
- With a key, the incident text and matched tickets are sent to an external provider. Before using real customer data, check its data retention terms (Groq doesn't keep requests by default).

### Design decisions and trade-offs

I think this solution provides a good base because:
- it doesn't rely fully on LLMs, where it would be hard to judge their response; this is a data problem, so a data-backed approach is better. Whether to suggest anything is decided by code and is reproducible.
- it follows the RAG (retrieval-augmented generation) pattern: the LLM only works from real past tickets, and its citations are checked.
- there are multiple guardrails (the threshold, the agreement check, the LLM's veto); we'd rather say "not confident" than suggest the wrong fix.
- it works fully without an LLM; the LLM is an improvement on top, not a dependency.
- it's a POST rather than a GET because the input is free text: no URL length limits, and the description stays out of URLs and access logs.

### Evaluation and confidence
- Everything except the LLM is deterministic (the same text and model give the same vectors and the same answer), so it is tested with fixed expectations:
  - unit tests for the ranking and the agreement check
  - API tests for the endpoint's behaviour (abstention reasons, open and legacy tickets excluded, tenant isolation)
  - a small regression set on both tenants' real data (`tests/test_similarity_quality.py`): 11 paraphrased incidents that must get the right resolution, plus a near miss and 5 off-topic queries that must get none. It runs in CI.
- The threshold of 0.40 comes from that set: correct matches scored 0.43 and above, wrong or unrelated ones 0.37 at most, so any value in between works. This is a small set on synthetic data, so the value is likely an overfit; a real deployment would need a proper evaluation (see below).
- The LLM client is tested against a fake API (the request, answer validation, the fallback on every kind of failure), but the LLM's decisions and wording are not evaluated yet.

### Future improvements
- We could try to give the LLM more power, e.g. lower the embeddings threshold and let the LLM choose among the top distinct problems. This could catch more difficult cases where relevance is not evident through text similarity alone. For now, I consider this risky, but we could experiment. We'd need to evaluate the LLM's decision carefully, gathering precision, recall, F1 and the rate of wrong suggestions on unrelated queries.
- A proper evaluation set: more paraphrases, hard negatives (similar wording, different problem), and on real data leave-one-out (each resolved ticket used as a query against the others). The same set would compare title-only vs title + description, and evaluate the LLM.
- Embeddings are currently calculated in the upload step. We could do that asynchronously, to take this computation off the upload's hot path. In production, existing tickets would need a one-off backfill (assuming we are adding part 2 after we already have tickets in the system).
- Currently, the agreement check is direct text comparison; in the future, we should compare resolutions by embedding similarity too, so differently worded descriptions of the same fix count as agreeing.
- Better retrieval: keyword search alongside vectors, so specific terms like "port" match. An LLM could also paraphrase the query or extract keywords, and we'd search with those.
- Results of the similarity endpoint aren't stored. In a production system we'd likely store them (and the user's feedback), to measure the model's performance and do other analytics.
- As data grows, scanning every past ticket becomes slow. Considering only recent tickets could help. We could explore other solutions too.
- We could consider tickets without a closing note in a future iteration. Important context can be taken from ticket comments etc. This data is not currently available, so this is out of scope.