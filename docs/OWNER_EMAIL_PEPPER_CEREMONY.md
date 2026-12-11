# Owner-email pepper — key ceremony & transport

This document describes how the **blind-index pepper** for the lineage-assets
`owner_email_hash` field is stored, transported, and rotated. The index maths
itself is HMAC-SHA256 (see `SCHEMA.md` and `scripts/lib/blind_index.py`); a
public-key index would be simultaneously guessable and non-deterministic, so the
key pair below is used **only to wrap/transport the pepper**, never as the index.

## Where each secret lives

| Secret | Location | Published? |
|---|---|---|
| `owner_email_pepper` | autopilot vault (`/opt/truesight_autopilot/vault`) **and** repo secret `OWNER_EMAIL_PEPPER` on `TrueSightDAO/lineage-assets` **and** `dao_protocol` (Edgar) `.env` as `DAO_PROTOCOL_OWNER_EMAIL_PEPPER` | No |
| `owner_email_pepper_wrap_private` (RSA-2048 private key) | autopilot vault **only** | No |
| `owner_email_pepper_wrap_public` (RSA-2048 public key) | vault **and** `keys/owner_email_pepper_wrap.pub.pem` in this repo | **Yes** (public by design) |

`GOOGLE_CREDENTIALS_JSON` (the Agroverse ledger-manager service account) is also a
repo secret on `lineage-assets`; it is unrelated to the pepper and is a standard
read-only Sheets credential.

The box cron (`sync_pending_caches.py`) does **not** compute tokens — it only
copies `owner_email_hash` out of the published index. Therefore the pepper is
required **in CI** and is deliberately **not** installed on the autopilot
box `.env` (keeps secret sprawl down).

> **Updated 2026-12-11.** This paragraph used to say the pepper was "required
> only in CI and deliberately not installed on a box". That was true while CI was
> the only consumer. It is **no longer true**: Edgar (`dao_protocol`) computes
> `owner_email_hash` at request time for `POST /dao/my-trees-hash`, so the pepper
> must also live in Edgar's `.env`. See *Installing the pepper on Edgar* below.
> The autopilot box `.env` still does **not** carry it — the vault is enough
> there, because `app.vault` reads it directly.

## Wrapping the pepper for transport

Only needed when handing the pepper to a new environment. Requires the public
key (this repo) and the plaintext pepper (vault):

```bash
# 1. write the plaintext pepper to a temp file (from the vault)
python3 - <<'PY'
import sys; sys.path.insert(0, '/opt/truesight_autopilot')
from app.vault import get_vault
open('/tmp/pepper.txt', 'w').write(get_vault().get_value('owner_email_pepper'))
PY

# 2. wrap it with the public key (RSA-OAEP / PKCS#1 v1.5)
openssl pkeyutl -encrypt -pubin \
  -inkey keys/owner_email_pepper_wrap.pub.pem \
  -in /tmp/pepper.txt -out /tmp/pepper.enc

# 3. scrub the plaintext
shred -u /tmp/pepper.txt
```

The resulting `pepper.enc` is safe to move over any channel. To unwrap, the
holder needs the **private** key (vault-only):

```bash
python3 - <<'PY'
import sys; sys.path.insert(0, '/opt/truesight_autopilot')
from app.vault import get_vault
open('/tmp/priv.pem', 'w').write(get_vault().get_value('owner_email_pepper_wrap_private'))
PY
openssl pkeyutl -decrypt -inkey /tmp/priv.pem -in /tmp/pepper.enc -out /tmp/pepper.txt
shred -u /tmp/priv.pem
```

## Installing the pepper on Edgar (`dao_protocol`)

Needed because `POST /dao/my-trees-hash` resolves a buyer's tree cache file by
computing `owner_email_hash` **at request time**. Without the pepper the endpoint
fails closed with **HTTP 503** (`"Lookup is temporarily unavailable"`) — it does
**not** fall back to an unpeppered hash.

### The env-name trap (read this first)

`truesight_dao_client/server/config.py` declares the field with
`env_prefix="DAO_PROTOCOL_"`. The key Edgar actually reads is therefore:

```
DAO_PROTOCOL_OWNER_EMAIL_PEPPER
```

**Not** `OWNER_EMAIL_PEPPER` — that is the name of the GitHub Actions secret, and
it is the only name a naive `grep` will find, so it is the easy mistake. Writing
the bare name yields a successful-looking install that changes **nothing**:
`Settings.owner_email_pepper` stays `""` and the endpoint keeps returning 503.

### Procedure

1. Retrieve the pepper from the autopilot vault — never print it:

   ```bash
   python3 - <<'PY'
   import sys; sys.path.insert(0, '/opt/truesight_autopilot')
   from app.vault import get_vault
   print(len(get_vault().get_value('owner_email_pepper')))   # expect 64
   PY
   ```

2. Transport it with a **session-sealed envelope** when the two boxes cannot SSH
to each other (true for autopilot → `dao_protocol`). A throwaway keypair on the
*target* means the plaintext pepper never crosses a log, an argument list, or a
temp file in the clear:

   - On the target: generate an ephemeral RSA key, keep the private half local.
     `openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out priv.pem`
   - On the source: encrypt to the target's public half, in memory.
     `openssl pkeyutl -encrypt -pubin -inkey pub.pem -pkeyopt rsa_padding_mode:oaep -pkeyopt rsa_oaep_md:sha256`
   - On the target: decrypt with the ephemeral private key, append to `.env`,
     then `shred -u priv.pem`.

   The long-lived `owner_email_pepper_wrap_*` keypair described above also works
   for this; the ephemeral variant avoids reusing the long-lived private key for
   a routine install.

3. Append to `/home/ubuntu/dao_protocol/.env` (perms must stay `600`):

   ```
   # Blind-index pepper for POST /dao/my-trees-hash. Must equal the lineage-assets
   # Actions secret of the same purpose, else tokens match no cache file.
   DAO_PROTOCOL_OWNER_EMAIL_PEPPER=<64-char value>
   ```

4. `sudo systemctl restart truesight-dao-protocol.service`

systemd loads `/home/ubuntu/dao_protocol/.env` via `EnvironmentFiles`, so the
value survives restarts and host reboots — no need to re-install.

## Verifying the install

Check all five layers; any one alone can lie to you.

```bash
cd /home/ubuntu/dao_protocol

# 1. running process actually has it (name + length only)
PID=$(systemctl show -p MainPID --value truesight-dao-protocol.service)
sudo tr '\0' '\n' < /proc/$PID/environ | awk -F= \
  '/^DAO_PROTOCOL_OWNER_EMAIL_PEPPER=/{print "len:", length($2)}'   # 64

# 2. pydantic Settings resolves it (the real test)
.venv/bin/python -c "
from truesight_dao_client.server.config import get_settings
print(len(get_settings().owner_email_pepper))"                    # 64

# 3. env file hygiene
stat -c '%a' .env                                                  # 600
grep -c '^DAO_PROTOCOL_OWNER_EMAIL_PEPPER=' .env                    # 1
grep -c '^OWNER_EMAIL_PEPPER=' .env                                 # 0

# 4. live endpoint (expect 200 + a token, not 503)
curl -s -X POST http://127.0.0.1:8010/dao/my-trees-hash \
  -H 'Content-Type: application/json' \
  -d '{"email":"gary@truesight.me"}'                              # {"token":"d1c0e15b9f81cb23",...}

# 5. endpoint test suite
.venv/bin/python -m pytest tests/test_my_trees_hash.py -q          # 12 passed
```

**Cross-check the value is the *right* pepper, not merely present:** the token it
returns must equal the one already published for that owner in `qrs_index.json`.
A wrong pepper yields HTTP 200 with tokens that match no cache file — a silent
failure that looks like an empty account, not an error.

## Fail-closed behaviour

If `OWNER_EMAIL_PEPPER` is unset in CI, `compute_owner_email_hash()` returns
`None` and `owner_email_hash` is published **blank** — an unpeppered SHA-256 of an
email is guessable and is **never** used as a fallback. The workflow raises a
`::warning::` in that case.

## Rotation

Rotating the pepper **invalidates every previously published token** (all owner
lookups break until the cache is rebuilt). Treat rotation as a key ceremony:

1. Generate a new value and `vault.update('owner_email_pepper', new)`.
2. `gh secret set OWNER_EMAIL_PEPPER --repo TrueSightDAO/lineage-assets`.
3. Trigger `sync-lineage-assets.yml` (`workflow_dispatch`) to republish tokens.
