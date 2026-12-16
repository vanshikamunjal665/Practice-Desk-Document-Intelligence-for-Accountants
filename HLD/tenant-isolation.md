# Firm and Client Isolation

```mermaid
flowchart TD
    R[Any API request with session token] --> M{Has membership for firm_id?}
    M -- no --> D[403]
    M -- yes --> ROLE{Role?}
    ROLE -- owner/admin --> OK[All clients in this firm]
    ROLE -- accountant/client --> A{client_assignments row?}
    A -- no --> D
    A -- yes --> OK
    OK --> DOC{Does request name a document?}
    DOC -- yes --> OWN{Look up document's real firm/client and re-check}
    OWN -- mismatch --> D
    OWN -- match --> ALLOW
    DOC -- no --> ALLOW
```

Enforced surfaces: uploads, status lists, metadata, page text, extracted JSON, original files, highlighted page images, search evidence, chat history, exports and active-context switching.

Demo topology:

| Firm | Users | Clients |
|---|---|---|
| Atlas Advisory | owner, admin, accountant, unassigned accountant, three client users | Juniper Transit, Meridian Venue Works, Cedar Fulfilment, OCR and Recovery |
| Summit Bookkeeping | owner, accountant | Orchard Studio |

The Atlas accountant is deliberately not assigned to Meridian. Cross-firm and unassigned requests are covered by automated tests.
