#!/usr/bin/env bash
# One-time bootstrap of ChatLPT's grant (D31, docs/references/payment-stack.md#grant-bootstrap-and-per-user-allotment-d31).
# Creates the grant in Batteries and writes its id to CHATLPT_TENANT_ID in deploy/.env: a tenant's id is its
# grant's id (builder-core D83). The app allots each user from it before their first paid call; there is no
# shared key (builder-core D82). Requires the clearinghouse service to be healthy.
set -euo pipefail
cd "$(dirname "$0")"
AMOUNT_USD="${1:-5}"
ENV_FILE=.env
[ -f "$ENV_FILE" ] || { echo "copy .env.example to .env first" >&2; exit 1; }
# A value, not the example's trailing comment: the untouched line is "CHATLPT_TENANT_ID=   # ...".
if grep -qE '^CHATLPT_TENANT_ID=[^[:space:]#]' "$ENV_FILE"; then
  echo "CHATLPT_TENANT_ID is already set in $ENV_FILE; refusing to create another grant" >&2
  exit 1
fi
ch() { docker compose exec -T clearinghouse clearinghouse --db-path /data/clearinghouse.db "$@"; }
echo "creating grant (\$$AMOUNT_USD)…"
GRANT_JSON=$(ch grant create --name ChatLPT --sponsor ChatLPT --amount-usd "$AMOUNT_USD" --status active)
GRANT_ID=$(printf '%s' "$GRANT_JSON" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("id") or d["grant"]["id"])')
echo "grant $GRANT_ID"
python3 - "$ENV_FILE" "$GRANT_ID" <<'PY'
import re, sys, pathlib
path, grant = sys.argv[1:]
text = pathlib.Path(path).read_text()
line = f"CHATLPT_TENANT_ID={grant}"
text, n = re.subn(r"^CHATLPT_TENANT_ID=.*$", line, text, flags=re.M)
if n == 0:
    text += f"\n{line}\n"
pathlib.Path(path).write_text(text)
PY
chmod 600 "$ENV_FILE"
echo "wrote CHATLPT_TENANT_ID=$GRANT_ID to $ENV_FILE"
echo "now: docker compose up -d chatlpt"
