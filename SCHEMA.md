# Per-QR JSON schema

Each file in `qrs/` carries one QR-coded asset's full provenance. The
schema below is the v0 wrapper; per-asset-type fields extend `lineage`
and `events` without changing the wrapper.

## Wrapper (every file)

```jsonc
{
  "qr_id":         "string",     // matches filename (without .json)
  "asset_type":    "string",     // cacao_bag | tree | drum | membership | ...
  "schema_version": "v0",
  "minted_at":     "ISO 8601 timestamp",
  "minted_by":     "string",     // contributor name on the DAO contributors sheet
  "status":        "MINTED|CONSIGNMENT|SOLD|RETIRED",
  "current_holder": {            // null when not held by a partner (e.g. SOLD direct)
    "partner_id": "string",
    "partner_name": "string"
  },
  "lineage":   { ... type-specific ... },
  "events":    [ ... append-only history ... ],
  "qr_image_url": "string",      // raw.github URL into the qr_codes repo
  "scan_target":  "string",      // canonical truesight.me/qr/?id=<qr_id> URL
  "edgar_resolve_url": "string"  // edgar.truesight.me/agroverse/qr-code-check?qr_code=<qr_id>
}
```

## `events` array (every file)

Append-only history. Each event:

```jsonc
{
  "type":  "minted | consigned | sold | retired | restocked | <type-specific>",
  "at":    "ISO 8601 timestamp",
  "by":    "string (contributor name)",
  "to":    "string (recipient partner_id or contributor)",  // optional
  "notes": "string"                                         // optional
}
```

Events are append-only — never edit historical events, only append new
ones. If a status correction is needed, append a `corrected` event
referencing the prior event.

## PII & the owner blind index

The wrapper and index carry **no raw PII**. Owner attribution is exposed only
as a peppered **blind index** so the app can answer *"which bags are mine?"*
without the email ever being stored or published:

```jsonc
"owner_email_hash":    "string|null"  // HMAC_SHA256(pepper,lower(email))[:16]
"owner_email_present": true|false     // is an owner email on file at all?
```

- Same email -> same token (16 hex chars), so bags can be grouped by owner.
- The **pepper** (`OWNER_EMAIL_PEPPER`, env only) is a secret and is never
  committed or written into any JSON. **With no pepper set the field is
  `null`/empty** -- an unpeppered hash would be guessable, so we fail closed.
- Rotating the pepper invalidates every published token: a key ceremony.
- Trade-off: equal tokens publicly link one owner's bags to *each other* (not
  to their identity) -- inherent to a blind index, accepted deliberately.

### The guardian email is NEVER published

The sheet's `Tree Guardian Email` column (currently **`AJ`**, added 2026-12-12
under KAN-251) is a **real address supplied by the buyer**, and it is the only
raw email this system ever holds. It follows a deliberately different rule from
`owner_email_hash`:

- **Sheet only.** It lives in the `Agroverse QR codes` tab and nowhere else.
  It is never copied into `qrs/<qr_id>.json`, never into `trees/`, never into
  a cert PDF path, never into an event payload that gets committed.
- Unlike the *owner* email -- which is published as a blind index so buyers can
  find their own assets -- the guardian email has **no published form at all**.
  There is no token, no hash, no partial. The guardian's consent covers *one
  certificate email*, not a public artefact.
- **Enforced, not documented.** `scripts/lib/manifest.py` carries an explicit
  `NEVER_PUBLISHED_COLUMNS` list, and index `35` is deliberately **absent** from
  the `COL` map so `cell(row, ...)` cannot reach it. A test
  (`tests/test_guardian_email_never_published.py`) fails the build if the value
  appears anywhere in a built manifest, if anyone maps it into `COL`, or if any
  published file contains an `@`.
- Certificate PDFs are routinely named with the buyer's address, so **URL and
  filename fields are scanned too**, not just the obvious email fields.

If a future change wants the guardian's name published (the *name*, not the
address, is already published as `tree_guardian_name` from column `AD`) that is a
different field with a different risk profile -- do not relax this rule to
achieve it.

> On this tab note three similarly-named columns that are **different fields**:
> `AC` `Linked Plot ID`, `AF` `Tree Planted Plot ID`, `AG` `Tree Planted Plot
> Name`. Resolve columns by header label, never by position -- `seed_from_sheet.py`
> validates the live header against `EXPECTED_HEADERS` and **fails closed** on
> any drift.

## Asset-type extensions

### `cacao_bag` (v0 — shipping today)

```jsonc
"lineage": {
  "farm":         "string",       // e.g. Fazenda Santa Ana
  "state":        "string",       // e.g. Bahia
  "country":      "string",       // e.g. Brazil
  "harvest_year": "string",       // e.g. 2024
  "sku":          "string",       // e.g. 8-ounce-organic-cacao-nibs
  "linked_tree":  "string",       // optional — tree record id this bag financed
                                  // (SunMint Tree Planting col R -> col D; seeded
                                  // by seed_from_sheet.py, never a hand edit)
  "linked_at":    "ISO 8601"      // optional — when the link was recorded
}
```

### `tree` (planned — Sunmint tree planting)

```jsonc
"lineage": {
  "farm":         "string",
  "location":     "string",       // GPS coordinates or area name
  "species":      "string",
  "planted_at":   "ISO 8601 date",
  "planter":      "string",
  "sponsor":      "string"        // optional — which cacao purchase financed it
}
```

### `drum` (planned — capoeira instrument provenance)

```jsonc
"lineage": {
  "maker":        "string",
  "wood_species": "string",
  "made_at":      "ISO 8601 date",
  "tradition":    "string"        // capoeira mestre lineage attribution
}
```

### `membership` (planned — DAO membership cards)

```jsonc
"lineage": {
  "contributor_name": "string",
  "joined_at":        "ISO 8601 date",
  "membership_tier":  "string"
}
```

## Adding a new asset type

1. Extend this doc with a new `lineage` block under "Asset-type extensions"
2. Pick an `asset_type` string value (snake_case, singular noun)
3. Add a render branch in `truesight_me_beta/qr/index.html` that recognises
   the new `asset_type` and renders the lineage block appropriately
4. No new path conventions, no new repos — just one new entry in this schema
   and one new render branch

The whole point of the JSON-per-QR + asset_type-as-field design is that new
asset types are an additive operation. The URL doesn't change. The folder
structure doesn't change. The renderer dispatches on the field.

## Versioning

`schema_version` is currently `v0`. When breaking changes happen:

- Bump to `v1` on new files
- Keep `v0` files readable; renderer handles both
- Document the migration in this file under a new "Version history" section
- Never silently rewrite existing files to a new schema version
