#!/usr/bin/env bash
# Run the busy_integration tests on Odoo 18, 19 and 20.
#
# The module is copied per version with the manifest version prefixed by the
# Odoo series (18.0.x / 19.0.x / 20.0.x), as each release branch carries it.
# Needs RUNTIME pointing at a folder with busy18.conf, busy19.conf, busy20.conf
# whose addons_path starts with $RUNTIME/busy-addons-<v>.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
RUNTIME="${RUNTIME:?set RUNTIME to the folder holding venv18, venv20 and odoo18/19/20-community}"
VERSIONS="${*:-18 19 20}"
# ENTERPRISE=1 also installs account_accountant (needs the enterprise addons on the path).
MODULES="busy_integration"; SUFFIX="t"
if [ "${ENTERPRISE:-0}" = 1 ]; then MODULES="account_accountant,busy_integration"; SUFFIX="e"; fi
BASE_VERSION="$(sed -n 's/.*"version": "[0-9]*\.0\.\([0-9.]*\)".*/\1/p' "$HERE/busy_integration/__manifest__.py")"

python_for() {
  case "$1" in
    18) echo "$RUNTIME/venv18/bin/python" ;;
    19) echo "${PY19:-$RUNTIME/venv19/bin/python}" ;;
    20) echo "$RUNTIME/venv20/bin/python" ;;
  esac
}
port_for() { [ "$1" = 20 ] && echo 5434 || echo 5432; }

for v in $VERSIONS; do
  dest="$RUNTIME/busy-addons-$v"
  rm -rf "$dest/busy_integration"; mkdir -p "$dest"
  rsync -a --exclude __pycache__ "$HERE/busy_integration" "$dest/"
  sed -i.bak "s/\"version\": \"[0-9]*\.0\./\"version\": \"$v.0./" "$dest/busy_integration/__manifest__.py"
  rm -f "$dest/busy_integration/__manifest__.py.bak"
  if [ "$v" -ge 20 ]; then
    # Odoo 20 replaced ir.model.access and ir.rule with ir.access.
    python3 - "$dest/busy_integration/__manifest__.py" <<'PY'
import sys
p = sys.argv[1]
s = open(p).read()
s = s.replace('"security/ir.model.access.csv",\n        "security/ir_rule_data.xml",', '"security/ir.access.csv",')
open(p, "w").write(s)
PY
  else
    rm -f "$dest/busy_integration/security/ir.access.csv"
  fi
  py="$(python_for "$v")"
  "$py" - "$v" "$(port_for "$v")" "$SUFFIX" <<'PY'
import sys, psycopg2
name = "busy%s_%s" % (sys.argv[1], sys.argv[3])
c = psycopg2.connect(host="127.0.0.1", port=int(sys.argv[2]), user="odoo", password="odoo", dbname="postgres")
c.autocommit = True
cur = c.cursor()
cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s", (name,))
cur.execute('DROP DATABASE IF EXISTS "%s"' % name)
PY
  log="$RUNTIME/busy${v}_${SUFFIX}_test.log"
  "$py" "$RUNTIME/odoo$v-community/odoo-bin" -c "$RUNTIME/busy$v.conf" -d "busy${v}_${SUFFIX}" \
    -i "$MODULES" --test-enable --test-tags /busy_integration --stop-after-init --no-http \
    --log-level=info > "$log" 2>&1 &
done
wait
status=0
for v in $VERSIONS; do
  log="$RUNTIME/busy${v}_${SUFFIX}_test.log"
  summary="$(grep -E 'of [0-9]+ tests' "$log" | tail -1 | sed 's/.*odoo.tests.result: //')"
  echo "Odoo $v [$MODULES] ($BASE_VERSION): ${summary:-no test summary, see $log}"
  if grep -qE ' (ERROR|CRITICAL) ' "$log" || ! grep -q ' 0 failed, 0 error' "$log" || grep -q 'of 0 tests' "$log"; then
    status=1
    grep -E ' (ERROR|CRITICAL) |FAIL:' "$log" | head -20
  fi
done
exit $status
