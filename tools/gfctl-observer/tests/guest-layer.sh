#!/bin/bash
# Called only by the independently guarded offline VM harness with an attached read-only test payload.
set -euo pipefail
export LC_ALL=C
test "$(id -u)" = 0 && test -n "${GF3_TEST_NONCE:-}" && test -n "${GF3_TEST_PAYLOAD:-}"
case "$(hostname)" in gf3ev-installer-*) ;; *) exit 69;; esac
test -z "$(ip -4 route show default)" && test -z "$(ip -6 route show default)"
test ! -e /opt/gfctl-observer && test ! -e /opt/gf && test ! -e /var/lib/gf3-deploy
w="/root/gf3-observer-layer-$GF3_TEST_NONCE"; umask 077; mkdir "$w"
# The source archive is created from exact Git blobs by the independent controller; no scripts are read from a network.
tar -xf "$GF3_TEST_PAYLOAD" -C "$w" --no-same-owner --no-same-permissions
cd "$w"
printf '%s  %s\n' "$GF3_APPROVED_OBSERVER_SHA" gfctl-observer.pyz | sha256sum --strict --status -c -
install -d -m 0700 /etc/gfctl-observer
printf '%s' "$GF3_LAB_PUBLIC_KEY_B64" | base64 -d > /etc/gfctl-observer/release.pem
/usr/bin/openssl pkeyutl -verify -rawin -pubin -inkey /etc/gfctl-observer/release.pem -in gfctl-observer.pyz -sigfile gfctl-observer.pyz.sig >/dev/null
/usr/bin/python3 -I -S -B ./gfctl-observer.pyz identity > ident.json
/usr/bin/python3 -I -S -B ./gfctl-observer.pyz > obs.json
/usr/bin/python3 -I -S -B -c 'import json; d=json.load(open("obs.json")); i=json.load(open("ident.json")); assert d["result"]=="OBSERVATION_ONLY" and d["application_writer"] is False and d["observed"]["active"] is None and d["observer"]["generation"] is None and i["source_sha"]==d["source_sha"];print("GF3_RESULT exact_package="+d["source_sha"]+" offline_clean_host_inventory=no_writer,absent_v1")'
test ! -e /opt/gfctl-observer
set +e
/usr/bin/python3 -I -S -B ./gfctl-observer.pyz plan place --witness /etc/gfctl-observer/missing-facts.json > plan.json
code=$?
set -e
test "$code" = 4 && test ! -e /opt/gfctl-observer
/usr/bin/python3 -I -S -B -c 'import json; d=json.load(open("plan.json")); assert d["result"]=="BLOCKED" and "v1 host identity" in d["reason"];print("GF3_RESULT clean_host_placement=blocked_for_actual_v1_baseline no_slot_or_unit_created=true")'
/usr/bin/python3 -B -m unittest discover -s tools/gfctl-observer/tests > contract.log 2>&1 || { tail -25 contract.log;exit 1; }
grep -q '^OK$' contract.log
count=$(sed -n 's/^Ran \([0-9][0-9]*\) tests.*/\1/p' contract.log); test "$count" -ge 22
echo "GF3_RESULT native_root_tests=$count skips=0 authority=real_files_real_signatures_operational_observations_synthetic"
echo "GF3_RESULT first_boot_os=$(sed -n 's/^VERSION_ID=//p' /etc/os-release) python=$(python3 -c 'import platform;print(platform.python_version())') openssl_version=$(openssl version | cut -d' ' -f1-2)"
test ! -e /opt/gfctl-observer && test ! -e /opt/gf && test ! -e /var/lib/gf3-deploy
