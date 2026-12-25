#!/usr/bin/env bash
# `publish-dataset.sh` — the publisher, against a fixture manifest and out-dir.
#
# It had no test, which is the shape of problem this repo keeps having: the script is the last thing
# between a bad artifact and every consumer, and the only way anyone knew a guard worked was that it had
# fired once. Each case below is a guard that must REFUSE, plus one happy path proving the refusals are
# not simply "this script always exits 1".
#
# `gh` is stubbed on PATH: it serves a fixture published manifest, records every upload, and answers the
# post-upload asset listing from what it recorded. Nothing here touches the network or a real release.
#
# EVERY CASE RUNS THROUGH `run_publish`, so the same cases can be run a second time through
# `den stage publish` (oxyc/den-dataset#27) with `DEN_PUBLISH_VIA=stage`. That second run is what the
# publish stage's faithfulness rests on: the stage wraps a script whose output is a release, so there are
# no bytes to diff the way the corpus and store stages are diffed, and the only way to show a guard still
# refuses through the wrapper is to run the refusals through it. A wrapper that swallowed an exit code
# would satisfy every argv comparison and fail here.
#
# Run: pipeline/publish-dataset.test.sh  ·  DEN_PUBLISH_VIA=stage …  ·  DEN_PUBLISH_VIA=check …
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
PUBLISH="$HERE/publish-dataset.sh"
# The publisher's ownership guard resolves producer paths and `git ls-files` against the working directory,
# so the script only works from the repo root. Run from anywhere else, every case here failed on the
# ownership guard instead of the thing it tests — a test that passes only when it is invoked one particular
# way is a test that will one day be believed for the wrong reason.
cd "$HERE/.." || exit 1
pass=0
fail=0

ok() { pass=$((pass + 1)); echo "  ok: $1"; }
bad() { fail=$((fail + 1)); echo "  FAIL: $1" >&2; }

# A scratch signing key for the whole run: every publish signs the meta, and one without a key is refused.
# Inherited through the environment, which is how it reaches the publisher through the stage too. The
# signer refuses a key other than the pinned one, so the scratch key's public half stands in for the pin.
KEYDIR="$(mktemp -d)"
trap 'rm -rf "$KEYDIR"' EXIT
python3 "$HERE/sign_manifest.py" keygen "$KEYDIR/key.pem" >/dev/null || { echo "keygen failed" >&2; exit 1; }
export DEN_DATASET_SIGNING_KEY="$KEYDIR/key.pem"
DEN_DATASET_PUBLIC_KEY="$(python3 "$HERE/sign_manifest.py" public-key)" || { echo "public-key failed" >&2; exit 1; }
export DEN_DATASET_PUBLIC_KEY
export DEN_PUBLISH_RETRY_SLEEP=0

# Does the meta's signature verify, with openssl, against the scratch key's public half?
signature_verifies() {
  python3 - "$HERE/sign_manifest.py" "$1" "$DEN_DATASET_SIGNING_KEY" <<'PY'
import base64, importlib.util, json, subprocess, sys, tempfile
spec = importlib.util.spec_from_file_location("sign_manifest", sys.argv[1])
sm = importlib.util.module_from_spec(spec); spec.loader.exec_module(sm)
meta = json.load(open(sys.argv[2]))
raw = meta.get("signature", "")
if not raw.startswith("ed25519:"):
    sys.exit(1)
with tempfile.TemporaryDirectory() as d:
    open(f"{d}/payload", "wb").write(sm.payload(meta))
    open(f"{d}/sig", "wb").write(base64.b64decode(raw[len("ed25519:"):]))
    subprocess.run(sm.openssl() + ["pkey", "-in", sys.argv[3], "-pubout", "-out", f"{d}/pub.pem"], check=True)
    done = subprocess.run(sm.openssl() + ["pkeyutl", "-verify", "-pubin", "-inkey", f"{d}/pub.pem", "-rawin",
                                          "-in", f"{d}/payload", "-sigfile", f"{d}/sig"], capture_output=True)
sys.exit(done.returncode)
PY
}

# A working tree for one case: a stub `gh`, an out-dir, and a "published" manifest for it to compare against.
setup() {
  WORK="$(mktemp -d)"
  DIR="$WORK/out"
  BIN="$WORK/bin"
  RELEASE_ASSETS="$WORK/release-assets"
  mkdir -p "$DIR" "$BIN" "$RELEASE_ASSETS"
  COMMIT_OBSERVATIONS="$WORK/commit-observations"
  : > "$COMMIT_OBSERVATIONS"
  UPLOADS="$WORK/uploads"
  : > "$UPLOADS"
  cat > "$BIN/gh" <<'STUB'
#!/usr/bin/env bash
# Enough of `gh release` for the publisher: view (exists / list assets), download (the published
# manifest), upload (record the basename).
set -euo pipefail
case "$2" in
  view)
    if [[ "$*" == *"--json assets"* ]]; then
      cat "$UPLOADS"
      for f in "$RELEASE_ASSETS"/*; do [ -f "$f" ] && basename "$f"; done
    fi
    exit 0 ;;
  download)
    out=""; dir=""; pattern=""; prev=""
    for a in "$@"; do
      [ "$prev" = "-O" ] && out="$a"
      [ "$prev" = "-D" ] && dir="$a"
      [ "$prev" = "-p" ] && pattern="$a"
      prev="$a"
    done
    [ -n "$dir" ] && out="$dir/$pattern"
    if [ -f "$RELEASE_ASSETS/$pattern" ]; then cp "$RELEASE_ASSETS/$pattern" "$out"; exit 0; fi
    if [ "$pattern" = "dataset.meta.json" ] && [ -f "$PUBLISHED_META" ]; then
      cp "$PUBLISHED_META" "$out"; exit 0
    fi
    if [[ "$pattern" = *.store ]] && [ -f "$PUBLISHED_STORE" ]; then
      cp "$PUBLISHED_STORE" "$out"; exit 0
    fi
    echo "release not found" >&2; exit 1 ;;
  upload)
    # data-latest's uploads in $UPLOADS, every other release's in $UPLOADS.<tag>.
    target="$UPLOADS"; [ "$3" = data-latest ] || target="$UPLOADS.$3"
    for a in "$@"; do
      if [ -f "$a" ]; then
        base="$(basename "$a")"
        if [ "${FAKE_FAIL_UPLOAD:-}" = "$(basename "$a")" ]; then
          echo "simulated upload failure for $(basename "$a")" >&2
          exit 1
        fi
        if { [ "${FAKE_CANCEL_AFTER_UPLOAD:-}" = proof ] && \
             [[ "$base" = dataset.meta.json.sha256-*.bundle ]]; }; then
          cp "$a" "$RELEASE_ASSETS/$base"
          kill -TERM "$PPID"
          exit 143
        fi
        if { [ "${FAKE_AMBIGUOUS_UPLOAD:-}" = "$(basename "$a")" ] || \
             { [ "${FAKE_AMBIGUOUS_UPLOAD:-}" = proof ] && [[ "$(basename "$a")" = dataset.meta.json.sha256-*.bundle ]]; }; } && \
           [ ! -f "$RELEASE_ASSETS/.ambiguous-upload-reported" ]; then
          cp "$a" "$RELEASE_ASSETS/$(basename "$a")"
          touch "$RELEASE_ASSETS/.ambiguous-upload-reported"
          echo "simulated lost success response for $(basename "$a")" >&2
          exit 1
        fi
        if [ "$base" = dataset.meta.json ] && [ "${FAKE_MANIFEST_BARRIER:-0}" -gt 0 ]; then
          touch "$RELEASE_ASSETS/.manifest-barrier.$PPID"
          waits=0
          while [ "$(find "$RELEASE_ASSETS" -name '.manifest-barrier.*' | wc -l | tr -d ' ')" \
              -lt "$FAKE_MANIFEST_BARRIER" ]; do
            waits=$((waits + 1))
            [ "$waits" -lt 500 ] || { echo "manifest barrier timed out" >&2; exit 1; }
            /bin/sleep 0.01
          done
        fi
        if [ "$base" = dataset.meta.json ] && [ "${FAKE_REQUIRE_COMMIT_PROOF:-0}" = 1 ]; then
          waits=0
          until mkdir "$RELEASE_ASSETS/.manifest-commit-lock" 2>/dev/null; do
            waits=$((waits + 1))
            [ "$waits" -lt 500 ] || { echo "manifest commit lock timed out" >&2; exit 1; }
            /bin/sleep 0.01
          done
          cp "$a" "$RELEASE_ASSETS/$base"
          digest="$(shasum -a 256 "$a" | cut -d' ' -f1)"
          proof="$RELEASE_ASSETS/dataset.meta.json.sha256-$digest.bundle"
          if [ -f "$proof" ] && [ "$(sed -n '1p' "$proof")" = "$digest" ]; then
            printf 'coherent %s\n' "$digest" >> "$COMMIT_OBSERVATIONS"
          else
            printf 'mismatch %s\n' "$digest" >> "$COMMIT_OBSERVATIONS"
          fi
          rmdir "$RELEASE_ASSETS/.manifest-commit-lock"
        elif [ "$3" = data-latest ]; then
          cp "$a" "$RELEASE_ASSETS/$base"
        fi
        printf '%s\n' "$base" >> "$target"
      fi
    done
    exit 0 ;;
  create) exit 0 ;;
  edit)
    # The release notes, kept so a case can read what the page would say.
    prev=""
    for a in "$@"; do
      [ "$prev" = "--notes-file" ] && cp "$a" "$RELEASE_ASSETS/.notes"
      prev="$a"
    done
    exit 0 ;;
esac
exit 0
STUB
  chmod +x "$BIN/gh"
  cat > "$BIN/cosign" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
expected_identity="https://github.com/oxyc/den-dataset/.github/workflows/daily.yml@refs/heads/main"
expected_issuer="https://token.actions.githubusercontent.com"
case "$1" in
  sign-blob)
    bundle=""; meta=""; prev=""
    for a in "$@"; do
      [ "$prev" = "--bundle" ] && bundle="$a"
      prev="$a"
      [[ "$a" != -* ]] && [ "$a" != "sign-blob" ] && meta="$a"
    done
    [ -n "$bundle" ] && [ -s "$meta" ]
    printf '%s\n%s\n%s\n' "$(shasum -a 256 "$meta" | cut -d' ' -f1)" \
      "${FAKE_COSIGN_IDENTITY:-$expected_identity}" "$expected_issuer" > "$bundle"
    ;;
  verify-blob)
    bundle=""; identity=""; issuer=""; prev=""
    for a in "$@"; do
      [ "$prev" = "--bundle" ] && bundle="$a"
      [ "$prev" = "--certificate-identity" ] && identity="$a"
      [ "$prev" = "--certificate-oidc-issuer" ] && issuer="$a"
      prev="$a"
    done
    [ "$identity" = "$expected_identity" ]
    [ "$issuer" = "$expected_issuer" ]
    [ "$(sed -n '1p' "$bundle")" = "$(shasum -a 256 "${!#}" | cut -d' ' -f1)" ]
    [ "$(sed -n '2p' "$bundle")" = "$identity" ]
    [ "$(sed -n '3p' "$bundle")" = "$issuer" ]
    ;;
  *) exit 2 ;;
esac
STUB
  chmod +x "$BIN/cosign"
  # A real out-dir holds the store's INPUTS beside it — labels, vectors, the cc0 experimental pair — and
  # none of them publish any more. They are here so the cases below prove that: what lands on the release
  # is the store and the meta, with these sitting right next to them untouched.
  printf 'unmanifested' > "$DIR/vectors-bge-m3.bin"
  printf '{"records":[]}' > "$DIR/labels-cc0.json"
  printf 'unmanifested' > "$DIR/vectors-cc0.bin"
  PUBLISHED_META="$WORK/published.json"
  PUBLISHED_STORE="$WORK/published.store"
  export UPLOADS PUBLISHED_META PUBLISHED_STORE RELEASE_ASSETS COMMIT_OBSERVATIONS
}

teardown() { rm -rf "$WORK"; }

# A blob and the manifest fields that describe it truthfully.
blob() {
  local name="$1" body="$2"
  printf '%s' "$body" > "$DIR/$name"
  shasum -a 256 "$DIR/$name" | cut -d' ' -f1
}

# A minimal but REAL manifest: the keys the guards actually read.
write_meta() {
  local version="${1:-aaaaaaaaaaaa}" labels_records="${2:-10}" extra="${3:-}"
  local labels_sha store_sha
  # The record COUNT has to be real: `manifest_counts.py --consistent` compares what the manifest
  # advertises against what the file holds, so a fixture with an empty records array is refused for that
  # rather than for the thing each case is testing — which is how this fixture was wrong the first time.
  #
  # The labels also carry the golden set's own answers, so the quality gate scores them 1.0 against the
  # committed golden set and baseline — the real gate, passing, rather than a stubbed one. `$MOOD` replaces
  # every mood, which is how a case makes the labels worse than what ships.
  python3 - "$DIR/labels-t02.json" "$labels_records" "$HERE/../data/eval/golden-large.json" "${MOOD:-}" <<'MKLABELS'
import json, sys
path, n, golden_path, mood = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
rows = {("movie", i + 1): {"tmdbId": i + 1, "mediaType": "movie", "primaryGenre": "Crime"} for i in range(n)}
for t in json.load(open(golden_path))["titles"]:
    moods = [mood] if mood else t.get("moods") or []
    rows[(t["mediaType"], t["tmdbId"])] = {
        "tmdbId": t["tmdbId"], "mediaType": t["mediaType"], "primaryGenre": t["primaryGenre"],
        "subgenres": [{"label": l, "confidence": 1.0} for l in (t.get("subgenres") or []) + (t.get("themes") or [])],
        "moods": [{"label": l, "confidence": 1.0} for l in moods]}
with open(path, "w") as fh:
    json.dump({"taxonomyVersion": "t02", "records": list(rows.values())}, fh)
MKLABELS
  labels_sha="$(shasum -a 256 "$DIR/labels-t02.json" | cut -d' ' -f1)"
  # A REAL store-v1 header. `manifest_counts.py` reads `row_count` from the file rather than trusting
  # `storeRecords` beside it, and `MUST_COUNT` turns an unreadable store into a refusal — so a store that
  # is just some bytes fails every case for the wrong reason.
  #
  # Its rows are movie:1..N with the `keys` and `vec_plot_has` sections the plot-vector gate reads; every
  # row has a vector unless `$NO_PLOT_VEC` (comma-separated tmdb ids) says otherwise.
  python3 - "$DIR/den-$version.store" "$labels_records" "${NO_PLOT_VEC:-}" \
    "${EXTRA_STORE_SECTION:-}" <<'MKSTORE'
import struct, sys
path, rows = sys.argv[1], int(sys.argv[2])
no_vec = {int(i) for i in sys.argv[3].split(",") if i}
keys = list(range(1, rows + 1))
sections = [("keys", struct.pack(f"<{rows}Q", *keys), 8),
            ("vec_plot_has", bytes(0 if k in no_vec else 1 for k in keys), 1)]
if sys.argv[4]:
    sections.append((sys.argv[4], bytes([1]) * rows, 1))
head = bytearray(64)
head[0:8] = b"DENSTOR1"
struct.pack_into("<I", head, 8, 1)            # format_version
struct.pack_into("<I", head, 12, 0x01020304)  # endianness
struct.pack_into("<I", head, 24, len(sections))
struct.pack_into("<I", head, 28, rows)        # row_count
table, body, at = b"", b"", 64 + 32 * len(sections)
for name, block, width in sections:
    pad = (-at) % 8
    body, at = body + b"\0" * pad, at + pad
    table += struct.pack("<16sQII", name.encode(), at, len(block), width)
    body, at = body + block, at + len(block)
with open(path, "wb") as fh:
    fh.write(bytes(head) + table + body)
MKSTORE
  store_sha="$(shasum -a 256 "$DIR/den-$version.store" | cut -d' ' -f1)"
  python3 - "$DIR/dataset.meta.json" "$version" "$labels_sha" "$store_sha" "$labels_records" "$extra" \
    "$HERE/../data/alias-decisions.json" "$HERE/../data/award-ceremony-merges.json" \
    "$HERE/../data/embed-canary.json" <<'PY'
import hashlib, json, sys
path, version, labels_sha, store_sha, records, extra, decisions, merges, canary = sys.argv[1:10]
meta = {
    "datasetVersion": version,
    "taxonomyVersion": "t02",
    "count": int(records),
    # Declared the way `finalize` still declares them — the publisher is what stops publishing them.
    "labelsFile": "labels-t02.json",
    "labelsSha256": labels_sha,
    "labelsRecords": int(records),
    "storeFile": f"den-{version}.store",
    "storeSha256": store_sha,
    "storeRecords": int(records),
    "embeddingSpace": json.load(open(canary))["spaceId"],
    # What the store build stamps: the committed decisions applied, and no collision left undecided.
    "aliasDecisions": {"sha256": hashlib.sha256(open(decisions, "rb").read()).hexdigest(),
                       "dropped": 0, "undecided": 0},
    # And every title several Wikidata items claim has its item chosen.
    "wikidataItems": {"ambiguous": []},
    # And the committed award ceremony merges, none stale.
    "awardMerges": {"sha256": hashlib.sha256(open(merges, "rb").read()).hexdigest(),
                    "applied": 7, "stale": []},
}
if extra:
    meta.update(json.loads(extra))
with open(path, "w") as fh:
    json.dump(meta, fh)
PY
  write_bundle_inputs "$version"
}

# The files the bundle gathers beside the store (`pipeline/published.py`): what the next run starts from. The
# contents are placeholders; what is under test is that they are gathered, recorded and uploaded.
write_bundle_inputs() {
  local version="$1"
  mkdir -p "$DIR/index"
  for f in "corpus-$version.jsonl.gz" "corpus-$version-entities.json.gz" "facts-$version.json" \
           labels-premise.json genres-moods.json doc-facts.json index/composition.json facts-fields.json \
           facts-entities.json; do
    printf '{}' > "$DIR/$f"
  done
  # The plot-vector gate reads the corpus rows, so this one has to be a gzip of rows (here, none).
  printf '' | gzip -n > "$DIR/corpus-$version.jsonl.gz"
}

# The manifest as it is "already published", so the drop/shrink guards have a baseline.
publish_baseline() {
  cp "$DIR/dataset.meta.json" "$PUBLISHED_META"
  local store
  store="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["storeFile"])' "$PUBLISHED_META")"
  cp "$DIR/$store" "$PUBLISHED_STORE"
}

# The publisher, invoked the way this run is testing it. Both forms take the publish dir as their only
# argument and leave the same two logs behind, so a case reads identically either way. The stage is given
# no `--dataset-version`: the store it uploads is named by the manifest, not by the declaration.
#
# `DEN_PUBLISH_VIA=check` runs every case through `--check` as well (oxyc/den-dataset#27), on a copy of the
# out-dir with the published manifest where `--check` reads it, and then publishes as the script does. The
# two verdicts must agree: `--check` refuses what the publish refuses, passes what it publishes, and uploads
# nothing either way. The one refusal it cannot share is the signing's, which it does not reach; the one it
# adds is a missing bundle, which a hand publish only warns about.
run_publish() {
  if [ "${DEN_PUBLISH_VIA:-script}" = "check" ]; then
    local checked="$WORK/checked" check_rc publish_rc
    rm -rf "$checked"; cp -a "$DIR" "$checked"; mkdir -p "$checked/published"
    [ -f "$PUBLISHED_META" ] && cp "$PUBLISHED_META" "$checked/published/dataset.meta.json"
    PATH="$BIN:$PATH" bash "$PUBLISH" "$checked" --check > "$WORK/check.log" 2>&1
    check_rc=$?
    [ ! -s "$UPLOADS" ] || bad "--check uploaded $(tr '\n' ' ' < "$UPLOADS")"
    PATH="$BIN:$PATH" bash "$PUBLISH" "$DIR" > "$WORK/out.log" 2> "$WORK/err.log"
    publish_rc=$?
    # One refusal is `--check`'s alone, and stricter: the daily job's artifact must carry the bundle, while
    # a publish typed by hand from a dir without its inputs goes out without one and says so.
    if [ "$publish_rc" -eq 0 ] && [ "$check_rc" -ne 0 ] \
       && ! { grep -q "artifact must carry it" "$WORK/check.log" && grep -q "no bundle" "$WORK/err.log"; }; then
      bad "--check refused what publishes: $(tail -3 "$WORK/check.log")"
    elif [ "$publish_rc" -ne 0 ] && [ "$check_rc" -eq 0 ] \
         && ! grep -qE "signing key|openssl could not" "$WORK/err.log"; then
      bad "--check passed what the publish refuses: $(tail -3 "$WORK/err.log")"
    elif [ "$check_rc" -eq 0 ] && ! grep -q "ready to publish" "$WORK/check.log"; then
      bad "--check passed without saying it is ready to publish"
    else
      ok "--check agrees with the publish"
    fi
    return "$publish_rc"
  elif [ "${DEN_PUBLISH_VIA:-script}" = "stage" ]; then
    PATH="$BIN:$PATH" python3 "$HERE/../den" stage publish --out-dir "$DIR" \
      > "$WORK/out.log" 2> "$WORK/err.log"
  else
    PATH="$BIN:$PATH" bash "$PUBLISH" "$DIR" > "$WORK/out.log" 2> "$WORK/err.log"
  fi
}

# --- the happy path, so a refusal below means something ------------------------------------------

echo "publish-dataset.sh (via ${DEN_PUBLISH_VIA:-script}):"
setup
write_meta
publish_baseline
if run_publish; then
  # THE CONTRACT: the store, its known-answer canary, and the manifest that describes both. The
  # labels this fixture's manifest declares are in the out-dir, hashed correctly, and must NOT go out.
  if [ "$(tr '\n' ' ' < "$UPLOADS")" = "den-aaaaaaaaaaaa.store embed-canary.json dataset.meta.json " ]; then
    ok "a publish uploads the store, canary and meta, in that order, and nothing else"
  else
    bad "the happy path uploaded $(tr '\n' ' ' < "$UPLOADS")"
  fi
  # The meta is the commit point and must be LAST: if a blob upload failed, the old meta has to stand.
  if [ "$(tail -1 "$UPLOADS")" = "dataset.meta.json" ]; then
    ok "the meta is uploaded last, as the commit point"
  else
    bad "the meta was not uploaded last"
  fi
  if grep -q "labelsFile" "$DIR/dataset.meta.json"; then
    bad "the published meta still declares the labels"
  else
    ok "the meta it publishes no longer declares a blob the release does not carry"
  fi
  grep -q '"microF1"' "$WORK/out.log" \
    && ok "the labels were scored against the golden set and passed the quality baseline" \
    || bad "the happy path published without scoring the labels"
  grep -q "alias gate: the store applied" "$WORK/out.log" \
    && ok "the store's alias decisions were checked" \
    || bad "the happy path published without the alias gate"
  signature_verifies "$DIR/dataset.meta.json" \
    && ok "the meta it publishes carries a signature that verifies against the key" \
    || bad "the published meta is unsigned, or its signature does not verify"
  grep -q "CC BY-SA 4.0" "$RELEASE_ASSETS/.notes" && grep -q "Wikipedia contributors" "$RELEASE_ASSETS/.notes" \
    && ok "the release notes carry the licence and the Wikipedia attribution" \
    || bad "the release notes lack the licence or the Wikipedia attribution"
  # oxyc/den-dataset#27: what the next daily run starts from, on its own release.
  grep -qx corpus.jsonl.gz "$UPLOADS.corpus-aaaaaaaaaaaa" 2>/dev/null \
    && grep -qx bundle.json "$UPLOADS.corpus-aaaaaaaaaaaa" \
    && ok "the bundle is published as corpus-<ver>, with its record" \
    || bad "the bundle was not published: $(cat "$UPLOADS.corpus-aaaaaaaaaaaa" 2>/dev/null | tr '\n' ' ')"
else
  bad "the happy path failed: $(tail -3 "$WORK/err.log")"
fi
teardown

# --- a store that silently loses an optional section -------------------------------------------------
#
# Readers tolerate optional sections so old stores remain valid. A rebuild dropping a section is a feature
# disappearing from the live dataset, and has to be an explicit retirement instead.

setup
EXTRA_STORE_SECTION=fan_picks_a write_meta
publish_baseline
write_meta
if run_publish; then
  bad "a store that dropped a published section went out"
else
  grep -q "store would lose sections" "$WORK/err.log" && grep -q "fan_picks_a" "$WORK/err.log" \
    && ok "a store missing a published section is refused and names it" \
    || bad "refused, but not for the missing section: $(tail -3 "$WORK/err.log")"
fi
[ ! -s "$UPLOADS" ] && ok "…and nothing was uploaded" || bad "it uploaded $(wc -l < "$UPLOADS") asset(s) first"
teardown

setup
EXTRA_STORE_SECTION=fan_picks_a write_meta
publish_baseline
write_meta
if DEN_ALLOW_DROPPING_STORE_SECTIONS="fan picks retired in a new store format" \
   DEN_STORE_REBUILD="retired fan picks" run_publish; then
  if python3 - "$DIR/dataset.meta.json" <<'PY'
import json, sys
value = json.load(open(sys.argv[1]))["droppedStoreSections"]
assert value == {"reason": "fan picks retired in a new store format", "sections": ["fan_picks_a"]}, value
PY
  then
    ok "a reasoned section retirement is recorded"
  else
    bad "the reasoned section retirement was not recorded"
  fi
else
  bad "a reasoned section retirement was refused: $(tail -3 "$WORK/err.log")"
fi
teardown

# --- signing -----------------------------------------------------------------------------
#
# Every publish went out unsigned, silently. With no key the publish is now refused, and only an explicit
# `--unsigned` lets one through.

setup
write_meta
publish_baseline
if DEN_DATASET_SIGNING_KEY="$WORK/no-such-key.pem" run_publish; then
  bad "a publish with no signing key went out"
else
  grep -q "no dataset signing key" "$WORK/err.log" && grep -q -- "--unsigned" "$WORK/err.log" \
    && ok "a publish with no signing key is refused, and the refusal names --unsigned" \
    || bad "refused, but not for the key: $(tail -3 "$WORK/err.log")"
fi
[ ! -s "$UPLOADS" ] && ok "…and nothing was uploaded" || bad "it uploaded $(wc -l < "$UPLOADS") asset(s) first"
teardown

# A key openssl cannot use is refused at the signing step, which runs before the first upload.
setup
write_meta
publish_baseline
printf 'not a key' > "$WORK/bad.pem"
if DEN_DATASET_SIGNING_KEY="$WORK/bad.pem" run_publish; then
  bad "a publish whose signing failed went out"
else
  grep -q "openssl could not" "$WORK/err.log" \
    && ok "a key that cannot sign is refused" \
    || bad "refused, but not for the signing: $(tail -3 "$WORK/err.log")"
fi
[ ! -s "$UPLOADS" ] && ok "…and nothing was uploaded" || bad "it uploaded $(wc -l < "$UPLOADS") asset(s) first"
teardown

# A real key that is not the one consumers pin: its signature would be refused everywhere.
setup
write_meta
publish_baseline
python3 "$HERE/sign_manifest.py" keygen "$WORK/other.pem" >/dev/null
if DEN_DATASET_SIGNING_KEY="$WORK/other.pem" run_publish; then
  bad "a meta signed with a key nobody pins went out"
else
  grep -q "not the dataset signing key" "$WORK/err.log" \
    && ok "a key other than the pinned one is refused" \
    || bad "refused, but not for the key: $(tail -3 "$WORK/err.log")"
fi
[ ! -s "$UPLOADS" ] && ok "…and nothing was uploaded" || bad "it uploaded $(wc -l < "$UPLOADS") asset(s) first"
teardown

# `--unsigned` is a flag of the script; the stage passes the out-dir alone, so through it there is no
# unsigned publish at all.
if [ "${DEN_PUBLISH_VIA:-script}" != "stage" ]; then
  setup
  # A signature left over from an earlier generation, which `finalize` would carry forward.
  write_meta aaaaaaaaaaaa 10 '{"signature": "ed25519:c3RhbGU="}'
  publish_baseline
  if DEN_DATASET_SIGNING_KEY="$WORK/no-such-key.pem" PATH="$BIN:$PATH" bash "$PUBLISH" "$DIR" --unsigned \
       > "$WORK/out.log" 2> "$WORK/err.log"; then
    grep -q "UNSIGNED" "$WORK/err.log" \
      && ok "--unsigned publishes without a key, and says so" \
      || bad "--unsigned published silently"
    grep -q '"signature"' "$DIR/dataset.meta.json" \
      && bad "--unsigned published a stale signature" \
      || ok "and drops a stale signature rather than publishing one that cannot verify"
  else
    bad "--unsigned was refused: $(tail -3 "$WORK/err.log")"
  fi
  teardown
fi

# --- labels that score below what ships ------------------------------------------------------------
#
# The quality gate ran as `|| true` for as long as it existed here, so a publish went out whatever the
# labels scored. The baseline is now the recorded scores of the shipped labels, and falling more than the
# recorded tolerance under any of them refuses before anything uploads.

setup
MOOD="Wrong" write_meta
publish_baseline
if run_publish; then
  bad "labels below the quality baseline published anyway"
else
  grep -q "below the baseline recorded" "$WORK/err.log" \
    && ok "labels scoring below the recorded quality baseline are refused" \
    || bad "refused, but not for the quality: $(tail -3 "$WORK/err.log")"
  grep -q "\-\-record" "$WORK/err.log" \
    && ok "and the refusal says how to accept a deliberate drop" \
    || bad "the quality refusal offered no way forward"
fi
[ ! -s "$UPLOADS" ] && ok "…and nothing was uploaded" || bad "it uploaded $(wc -l < "$UPLOADS") asset(s) first"
teardown

# --- the cutover: every retired key goes, and none of them reads as a dropped blob ------------------
#
# The publish that changes what `data-latest` carries is the one to get right. The published manifest still
# declares labels, vectors, metadata, premise and facets; this one declares none of them. That must NOT be
# reported as a dropped blob, because the operator's only way past that guard is DEN_ALLOW_DROPPING_BLOBS=1
# — which ALSO switches off the record-count guard and the "could not read the published manifest" guard,
# making the most consequential publish in the pipeline's history the one that checked the least.

setup
write_meta aaaaaaaaaaaa 10 '{"metadataFile":"metadata-aaaaaaaaaaaa.json","metadataSha256":"unused",
  "metadataRecords":10,"premiseVectorsFile":"vectors-premise.bin","premiseVectorsSha256":"unused",
  "premiseCount":10,"premiseDims":1024,"premiseEmbeddingModel":"bge-m3-premise",
  "facetsFile":"facets.bin","facetsSha256":"unused","labelsGzFile":"labels-t02.json.gz"}'
publish_baseline
write_meta aaaaaaaaaaaa 10   # this one declares only the labels finalize writes, and the store
if run_publish; then
  if [ "$(tr '\n' ' ' < "$UPLOADS")" = "den-aaaaaaaaaaaa.store embed-canary.json dataset.meta.json " ]; then
    ok "the first store-only publish goes out with no override, and carries only the store plus its canary"
  else
    bad "the cutover uploaded $(tr '\n' ' ' < "$UPLOADS")"
  fi
  # The rollback. Both copies of the old key set are otherwise gone — the prune rewrote the local manifest
  # and the publish clobbered the one on the release — while the blobs themselves are still on the release.
  if grep -q "labelsFile" "$DIR/dataset.meta.json.prepublish"; then
    ok "the manifest it replaced is kept beside it, so the cutover can be rolled back"
  else
    bad "no usable pre-publish manifest was kept"
  fi
else
  bad "the cutover was refused: $(tail -3 "$WORK/err.log")"
fi
teardown

# --- a hash that does not describe the file -------------------------------------------------------

setup
write_meta
publish_baseline
python3 - "$DIR/dataset.meta.json" <<'PY'
import json, sys
meta = json.load(open(sys.argv[1]))
meta["storeSha256"] = "0" * 64
json.dump(meta, open(sys.argv[1], "w"))
PY
if run_publish; then
  bad "a wrong sha256 published anyway"
else
  grep -q "hashes to" "$WORK/err.log" \
    && ok "a blob whose hash does not match the manifest is refused before anything uploads" \
    || bad "refused, but not for the hash: $(tail -2 "$WORK/err.log")"
fi
[ ! -s "$UPLOADS" ] && ok "…and nothing was uploaded" || bad "it uploaded $(wc -l < "$UPLOADS") asset(s) first"
teardown

# --- a manifest naming a blob that is not there ---------------------------------------------------

setup
write_meta
publish_baseline
mv "$DIR/den-aaaaaaaaaaaa.store" "$DIR/den-cccccccccccc.store"
if run_publish; then
  bad "a manifest naming a missing blob published anyway"
else
  grep -q "is not in" "$WORK/err.log" \
    && ok "a manifest naming a blob the out-dir does not hold is refused" \
    || bad "refused, but not for the missing file: $(tail -2 "$WORK/err.log")"
fi
teardown

# --- an out-dir with no store at all ---------------------------------------------------------------
#
# The store is the only artifact now, so an out-dir without one has nothing to publish. Before, the floor
# counted blobs and a dir full of inputs satisfied it — a publish could go out carrying no store.

setup
write_meta
publish_baseline
rm "$DIR"/den-*.store
if run_publish; then
  bad "an out-dir with no store published something"
else
  grep -q "no den-<version>.store" "$WORK/err.log" \
    && ok "an out-dir holding the inputs but no store is refused" \
    || bad "refused, but not for the missing store: $(tail -2 "$WORK/err.log")"
fi
teardown

# --- dropping a key the published manifest declares -----------------------------------------------
#
# The failure this exists for: `atlas-dataset-sync.sh` DELETES local blobs the new meta stops naming, so a
# publish takes a feature dark on den-atlas with no error on either side. With one artifact left, the key
# that can go missing is the store's, and a manifest with no store is a dataset with nothing in it.

setup
write_meta
publish_baseline
python3 - "$DIR/dataset.meta.json" <<'PY'
import json, sys
meta = json.load(open(sys.argv[1]))
for key in ("storeFile", "storeSha256", "storeRecords"):
    meta.pop(key)
json.dump(meta, open(sys.argv[1], "w"))
PY
if run_publish; then
  bad "a manifest dropping a published key went out"
else
  grep -q "declares files this one does not" "$WORK/err.log" \
    && ok "a manifest that drops a key the published one declares is refused" \
    || bad "refused, but not for the dropped key: $(tail -2 "$WORK/err.log")"
fi
teardown

# --- a blob that lost records ---------------------------------------------------------------------
#
# A file can stay declared and still shrink. A facts rebuild once dropped the 137 facts-only titles —
# invisible from every other artifact, and the only symptom was /recommend quietly losing library titles.

setup
write_meta aaaaaaaaaaaa 100
publish_baseline
write_meta aaaaaaaaaaaa 50
if run_publish; then
  bad "a shrunk blob published anyway"
else
  grep -q "would lose records" "$WORK/err.log" \
    && ok "a declared blob that lost records is refused" \
    || bad "refused, but not for the shrink: $(tail -2 "$WORK/err.log")"
fi
teardown

# --- a blob from a dead generation ----------------------------------------------------------------
#
# The live manifest really did carry `plot-facets-c85c707b0b18.json` under `datasetVersion 5b1c3213b6a1`:
# the file existed, its sha matched, its record count had not moved (nothing touched it) and its producer
# was registered. Only the NAME said it was a generation old.

setup
write_meta aaaaaaaaaaaa
publish_baseline
cp "$DIR/den-aaaaaaaaaaaa.store" "$DIR/den-bbbbbbbbbbbb.store"
python3 - "$DIR/dataset.meta.json" "$DIR/den-bbbbbbbbbbbb.store" <<'PY'
import hashlib, json, sys
meta = json.load(open(sys.argv[1]))
meta["storeFile"] = "den-bbbbbbbbbbbb.store"
meta["storeSha256"] = hashlib.sha256(open(sys.argv[2], "rb").read()).hexdigest()
json.dump(meta, open(sys.argv[1], "w"))
PY
if run_publish; then
  bad "a blob from a dead datasetVersion published anyway"
else
  grep -q "dead generation" "$WORK/err.log" \
    && ok "a blob whose filename carries another datasetVersion is refused" \
    || bad "refused, but not for the version: $(tail -2 "$WORK/err.log")"
fi
teardown

# --- one datasetVersion, one store ------------------------------------------------------------------
#
# This already happened and nothing saw it: two stores shipped as den-5b1c3213b6a1.store under
# datasetVersion 5b1c3213b6a1 with the same builtAt — 131,159,594 bytes, then 135,146,098. Every guard
# here keyed on the identifier, and the identifier was the thing that had stopped being unique. With the
# store as the only artifact, a rollback cannot name what it restores if a version can mean two files.

setup
write_meta aaaaaaaaaaaa
publish_baseline
# Same version, same filename, different bytes — the exact shape that shipped.
printf 'a different store' >> "$DIR/den-aaaaaaaaaaaa.store"
python3 - "$DIR/dataset.meta.json" "$DIR/den-aaaaaaaaaaaa.store" <<'PY'
import hashlib, json, os, sys
meta = json.load(open(sys.argv[1]))
meta["storeSha256"] = hashlib.sha256(open(sys.argv[2], "rb").read()).hexdigest()
meta["storeBytes"] = os.path.getsize(sys.argv[2])
json.dump(meta, open(sys.argv[1], "w"))
PY
if run_publish; then
  bad "a second, different store published under a version that already names one"
else
  grep -q "already published with a DIFFERENT store" "$WORK/err.log" \
    && ok "republishing a version whose store bytes changed is refused" \
    || bad "refused, but not for the identity: $(tail -2 "$WORK/err.log")"
fi
teardown

# --- and the override does NOT excuse it -------------------------------------------------------------
#
# DEN_ALLOW_DROPPING_BLOBS is for a deliberate shrink. There is no such thing as a deliberate silent
# identity collision, so the identity guard is deliberately not behind it.

setup
write_meta aaaaaaaaaaaa
publish_baseline
printf 'a different store' >> "$DIR/den-aaaaaaaaaaaa.store"
python3 - "$DIR/dataset.meta.json" "$DIR/den-aaaaaaaaaaaa.store" <<'PY'
import hashlib, json, os, sys
meta = json.load(open(sys.argv[1]))
meta["storeSha256"] = hashlib.sha256(open(sys.argv[2], "rb").read()).hexdigest()
meta["storeBytes"] = os.path.getsize(sys.argv[2])
json.dump(meta, open(sys.argv[1], "w"))
PY
if DEN_ALLOW_DROPPING_BLOBS=1 run_publish; then
  bad "the override let a version publish a second, different store"
else
  ok "the override does not excuse an identity collision"
fi
teardown

# --- a deliberate store rebuild, said out loud -------------------------------------------------------
#
# `datasetVersion` names the GENERATION, and check_filename_version.py requires every versioned filename
# to carry it — so a store rebuilt from an UNCHANGED corpus by a fixed writer legitimately keeps the same
# version. The fault was never that this happens; it was that it happened silently. So it is allowed when
# you say why, and the reason is written into the manifest the release carries.

setup
write_meta aaaaaaaaaaaa
publish_baseline
printf 'a rebuilt store' >> "$DIR/den-aaaaaaaaaaaa.store"
python3 - "$DIR/dataset.meta.json" "$DIR/den-aaaaaaaaaaaa.store" <<'PY'
import hashlib, json, os, sys
meta = json.load(open(sys.argv[1]))
meta["storeSha256"] = hashlib.sha256(open(sys.argv[2], "rb").read()).hexdigest()
meta["storeBytes"] = os.path.getsize(sys.argv[2])
json.dump(meta, open(sys.argv[1], "w"))
PY
if DEN_STORE_REBUILD="the label sections gained the premise pass" run_publish; then
  grep -q "store rebuilt within datasetVersion" "$WORK/out.log" \
    && ok "a stated rebuild is allowed and announced" \
    || bad "it published but said nothing: $(tail -3 "$WORK/out.log")"
  python3 -c '
import json, sys
meta = json.load(open(sys.argv[1]))
sys.exit(0 if meta.get("storeRebuild") == "the label sections gained the premise pass" else 1)
' "$DIR/dataset.meta.json" \
    && ok "and the reason is recorded in the manifest the release carries" \
    || bad "storeRebuild missing from the published manifest"
else
  bad "a stated rebuild was refused: $(tail -3 "$WORK/err.log")"
fi
teardown

# --- the override is deliberate, not accidental -----------------------------------------------------

setup
write_meta aaaaaaaaaaaa 100
publish_baseline
# A NEW version, because a store with different records is a different store — which the identity guard
# above now refuses to publish under the old one. That is the honest shape of a deliberate shrink: a new
# generation that happens to hold fewer records, not a version quietly meaning two files.
write_meta bbbbbbbbbbbb 50
if DEN_ALLOW_DROPPING_BLOBS=1 run_publish; then
  ok "DEN_ALLOW_DROPPING_BLOBS=1 lets a deliberate shrink through"
else
  bad "the override did not work: $(tail -3 "$WORK/err.log")"
fi
teardown

# --- a store built from an input that has since changed ----------------------------------------------
#
# The gap the store's input record closes. `data-latest` carries one blob, so the manifest
# names one blob, so the ownership guard checks one blob — while the labels, vectors, metadata, facts and
# corpus the store is BUILT from are still produced and no longer declared. Re-run the labelling producer,
# rebuild nothing, publish: the store is a generation behind a file sitting in the same directory, and
# until now every guard here passed.

setup
write_meta
# The out-dir already holds `vectors-bge-m3.bin` as an unmanifested input; record the store as having been
# built from it, then change it, which is what re-running its producer looks like from here.
recorded_sha="$(shasum -a 256 "$DIR/vectors-bge-m3.bin" | cut -d' ' -f1)"
python3 - "$DIR/dataset.meta.json" "$DIR/vectors-bge-m3.bin" "$recorded_sha" <<'PY'
import json, os, sys
meta_path, vectors, sha = sys.argv[1:4]
meta = json.load(open(meta_path))
meta["storeInputs"] = [{"arg": "vectors", "path": vectors, "sha256": sha,
                        "bytes": os.path.getsize(vectors), "mtime": int(os.path.getmtime(vectors))}]
json.dump(meta, open(meta_path, "w"))
PY
publish_baseline
printf 're-embedded' > "$DIR/vectors-bge-m3.bin"
if run_publish; then
  bad "a store built from a since-changed input published anyway"
else
  grep -q "not built from the inputs in this tree" "$WORK/err.log" \
    && ok "a store whose recorded input has changed since the build is refused" \
    || bad "refused, but not for the input: $(tail -3 "$WORK/err.log")"
fi
[ ! -s "$UPLOADS" ] && ok "…and nothing was uploaded" || bad "it uploaded $(wc -l < "$UPLOADS") asset(s) first"
teardown

# --- and the same store, published from a dir that no longer holds the input --------------------------
#
# The publish dir is allowed to hold only the store and the manifest — that is the point of the cutover —
# so an input it cannot see must not be a refusal. It must also not be a silence: the record is then the
# only evidence the store matches anything.

setup
write_meta
python3 - "$DIR/dataset.meta.json" <<'PY'
import json, sys
meta = json.load(open(sys.argv[1]))
meta["storeInputs"] = [{"arg": "vectors", "path": "elsewhere/vectors-bge-m3.bin", "sha256": "ab" * 32,
                        "bytes": 1, "mtime": 1}]
json.dump(meta, open(sys.argv[1], "w"))
PY
publish_baseline
rm "$DIR/vectors-bge-m3.bin"
if run_publish; then
  grep -q "not in this tree" "$WORK/err.log" \
    && ok "an input the publish dir does not hold is announced as unchecked, not refused" \
    || bad "it published but said nothing about the unchecked input"
else
  bad "an absent input was treated as a refusal: $(tail -3 "$WORK/err.log")"
fi
teardown

# --- a directory that was never finalized ------------------------------------------------------------
#
# An explicit argument is taken at its word. Falling back to ./data when the NAMED directory has no
# manifest meant a typo published ./data instead and reported success.

setup
if run_publish; then
  bad "an out-dir with no manifest published something"
else
  grep -q "no dataset.meta.json" "$WORK/err.log" \
    && ok "a named out-dir with no manifest is refused rather than falling back to ./data" \
    || bad "refused, but not for the missing manifest: $(tail -2 "$WORK/err.log")"
fi
teardown

# --- grounding: a title's plot must be about that title ----------------------------------------------
#
# oxyc/den-dataset#16. 1,066 titles in the shipped generation are grounded on a Wikipedia article that
# also grounds another title, so they carry that work's labels, facets and premise. The standing count
# warns — an absolute floor of zero would refuse every publish over a defect that has already shipped —
# but an INCREASE is refused, because the only thing that makes it worse is a re-ground and #27 proposes
# running one daily.

# An enriched tree grounding `$1` titles on one shared article, plus one title on its own.
write_enriched() {
  mkdir -p "$DIR/enriched"
  python3 - "$DIR/enriched/batch-1.json" "$1" <<'PY'
import json, sys
path, shared = sys.argv[1], int(sys.argv[2])
rows = [{"tmdbId": i + 1, "mediaType": "movie", "title": f"Wuthering Heights {i}", "hasWikiPlot": True,
         "overview": "the novel", "plotArticle": "Wuthering Heights", "plotLanguage": "en"}
        for i in range(shared)]
rows.append({"tmdbId": 900, "mediaType": "movie", "title": "Solaris", "hasWikiPlot": True,
             "overview": "its own plot", "plotArticle": "Solaris", "plotLanguage": "en"})
with open(path, "w") as fh:
    json.dump(rows, fh)
PY
}

setup
write_meta
write_enriched 2
publish_baseline
if run_publish; then
  # The count is stamped even on a clean publish — it is what the NEXT one ratchets against.
  if grep -q '"sharedPlotArticleTitles": 2' "$DIR/dataset.meta.json"; then
    ok "the shared-article count is stamped into the manifest as the next publish's baseline"
  else
    bad "no shared-article count was stamped: $(tail -3 "$WORK/out.log")"
  fi
  grep -q "another title : 2" "$WORK/out.log" \
    && ok "the standing violation is censused on every publish rather than staying invisible" \
    || bad "the census did not run: $(tail -5 "$WORK/out.log")"
  grep -q "plot-vector gate: all 2 titles" "$WORK/out.log" \
    && ok "the plot-vector gate read the store and passed it" \
    || bad "the plot-vector gate did not run: $(tail -5 "$WORK/out.log")"
else
  bad "a standing violation blocked the publish: $(tail -3 "$WORK/err.log")"
fi
teardown

# --- plot vectors: a title with a plot must have a vector (oxyc/den-dataset#10) -----------------------
#
# Spirited Away, One Piece, Bleach, Pokémon, Re:Zero and Off Campus shipped with a plot and no vector, so no
# More Like This, and nothing noticed. movie:2 has a plot in the enriched tree and no `vec_plot_has` in the
# store; the gate has no override.
setup
NO_PLOT_VEC=2 write_meta
write_enriched 2
publish_baseline
if run_publish; then
  bad "a title with a plot and no vector published anyway"
else
  if grep -q "have NO plot vector" "$WORK/err.log" && grep -q "Nothing uploaded" "$WORK/err.log"; then
    ok "a title with a plot and no plot vector is refused before anything is uploaded"
  else
    bad "refused, but not for the missing vector: $(tail -3 "$WORK/err.log")"
  fi
  grep -q "movie:2 .*'Wuthering Heights 1'" "$WORK/err.log" \
    && ok "the refusal names the title" \
    || bad "the refusal did not name the title: $(tail -5 "$WORK/err.log")"
  [ ! -s "$UPLOADS" ] \
    && ok "and nothing reached the release" \
    || bad "a refused publish still uploaded $(tr '\n' ' ' < "$UPLOADS")"
fi
teardown

# The same store and tree, but the corpus row for movie:2 says it has no plot: a title nothing has classified
# is held at its published source (`consolidate_corpus.py`), so a day that cannot buy classification ships no
# plot over a vector it cannot make. The row has to say so; the enriched tree alone never excuses it.
setup
NO_PLOT_VEC=2 write_meta
write_enriched 2
python3 - "$DIR/corpus-aaaaaaaaaaaa.jsonl.gz" <<'PY'
import gzip, json, sys
with gzip.open(sys.argv[1], "wt") as fh:
    fh.write(json.dumps({"key": "movie:2", "source": {"hasWikiPlot": False}}) + "\n")
PY
publish_baseline
if run_publish; then
  grep -q "held until classified" "$WORK/out.log" \
    && ok "a title held at a published row with no plot publishes, and the gate says it held it" \
    || bad "it published without saying it held a title: $(tail -5 "$WORK/out.log")"
else
  bad "a title held without a plot was refused: $(tail -3 "$WORK/err.log")"
fi
teardown

# The regression. The published manifest says 2; this tree grounds 3 titles on the one article.
setup
write_meta
write_enriched 2
publish_baseline
python3 - "$PUBLISHED_META" <<'PY'
import json, sys
meta = json.load(open(sys.argv[1]))
meta["sharedPlotArticleTitles"] = 2
json.dump(meta, open(sys.argv[1], "w"))
PY
write_enriched 3
if run_publish; then
  bad "grounding got worse and it published anyway"
else
  if grep -q "REGRESSED" "$WORK/err.log" && grep -q "Nothing uploaded" "$WORK/err.log"; then
    ok "a grounding regression is refused before anything is uploaded"
  else
    bad "refused, but not for the grounding: $(tail -3 "$WORK/err.log")"
  fi
  # A guard that refuses must name both sides and say what to do.
  grep -q "'Wuthering Heights'" "$WORK/out.log" \
    && ok "the refusal names the shared article and the titles on it" \
    || bad "the refusal did not name the article"
  grep -q "DEN_ALLOW_SHARED_PLOTS" "$WORK/err.log" \
    && ok "and says how to proceed deliberately" \
    || bad "the refusal offered no way forward"
  [ ! -s "$UPLOADS" ] \
    && ok "and nothing reached the release" \
    || bad "a refused publish still uploaded $(tr '\n' ' ' < "$UPLOADS")"
fi
teardown

# The override, which must state a reason and is recorded in the manifest.
setup
write_meta
write_enriched 2
publish_baseline
python3 - "$PUBLISHED_META" <<'PY'
import json, sys
meta = json.load(open(sys.argv[1]))
meta["sharedPlotArticleTitles"] = 2
json.dump(meta, open(sys.argv[1], "w"))
PY
write_enriched 3
if DEN_ALLOW_SHARED_PLOTS="re-grounded the Brontë cluster on purpose" run_publish; then
  grep -q "sharedPlotArticlesWaived" "$DIR/dataset.meta.json" \
    && ok "an accepted regression is recorded in the manifest, with its reason" \
    || bad "the override published but left no record of why"
else
  bad "the override did not let a deliberate regression through: $(tail -3 "$WORK/err.log")"
fi
teardown

# An out-dir with no enriched tree. `plotArticle` lives only there, so the census cannot be taken — that
# must SKIP loudly, not refuse, or every publish from a dir that carries only the store would be blocked.
setup
write_meta
publish_baseline
if run_publish; then
  grep -q "grounding guard: SKIPPED" "$WORK/err.log" \
    && ok "a publish dir with no enriched tree skips the census and says so" \
    || bad "it published with no word about the skipped census"
else
  bad "a missing enriched tree was treated as a refusal: $(tail -3 "$WORK/err.log")"
fi
teardown

# --- aliases: a collision nobody decided -----------------------------------------------------------------
#
# An alias that is another title's name puts its title at the top of a search for that name (Taxi Driver
# carried "Alien"). The store build records how many it ships; any at all is a refusal that says how to
# decide them.

# `$1` replaces the stamped aliasDecisions record; `null` removes it.
set_alias_record() {
  python3 - "$DIR/dataset.meta.json" "$1" <<'PY'
import json, sys
meta = json.load(open(sys.argv[1]))
record = json.loads(sys.argv[2])
if record is None:
    meta.pop("aliasDecisions")
else:
    meta["aliasDecisions"].update(record)
json.dump(meta, open(sys.argv[1], "w"))
PY
}

setup
write_meta
publish_baseline
set_alias_record '{"undecided": 3}'
if run_publish; then
  bad "a store shipping undecided alias collisions published anyway"
else
  grep -q "ships 3 alias(es) that are another title's name" "$WORK/err.log" \
    && ok "a store shipping an undecided alias collision is refused" \
    || bad "refused, but not for the aliases: $(tail -3 "$WORK/err.log")"
  grep -q "check_alias_collisions.py .* --review" "$WORK/err.log" && grep -q '"keep" or "drop"' "$WORK/err.log" \
    && ok "and the refusal says how to list and decide them" \
    || bad "the alias refusal offered no way forward"
fi
[ ! -s "$UPLOADS" ] && ok "…and nothing was uploaded" || bad "it uploaded $(wc -l < "$UPLOADS") asset(s) first"
teardown

# A drop decided after the store was built is not in the store. The record names the decisions it applied.
setup
write_meta
publish_baseline
set_alias_record "{\"sha256\": \"$(printf '%064d' 0)\"}"
if run_publish; then
  bad "a store built from other alias decisions published anyway"
else
  grep -q "the store applied a different" "$WORK/err.log" \
    && ok "a store built from alias decisions other than the committed ones is refused" \
    || bad "refused, but not for the decisions: $(tail -3 "$WORK/err.log")"
fi
teardown

# A store from a writer that never applied the decisions has no record at all — today's shipped store.
setup
write_meta
publish_baseline
set_alias_record null
if run_publish; then
  bad "a store with no alias record published anyway"
else
  grep -q "records no aliasDecisions" "$WORK/err.log" \
    && ok "a store that does not say it applied the alias decisions is refused" \
    || bad "refused, but not for the missing record: $(tail -3 "$WORK/err.log")"
fi
teardown

# --- wikidata items: a contested title nothing chose an item for ------------------------------------------
#
# Several Wikidata items claim one TMDB id and neither a rule nor a committed decision chose between them,
# so the title was written with no Wikidata fields and has no card.

# `$1` replaces the stamped wikidataItems record; `null` removes it.
set_item_record() {
  python3 - "$DIR/dataset.meta.json" "$1" <<'PY'
import json, sys
meta = json.load(open(sys.argv[1]))
record = json.loads(sys.argv[2])
if record is None:
    meta.pop("wikidataItems")
else:
    meta["wikidataItems"] = record
json.dump(meta, open(sys.argv[1], "w"))
PY
}

setup
write_meta
publish_baseline
set_item_record '{"ambiguous": ["tv:6618", "tv:70837"]}'
if run_publish; then
  grep -q "warning: 2 title(s) ship with no Wikidata fields" "$WORK/err.log" && grep -q "tv:6618, tv:70837" "$WORK/err.log" \
    && ok "a store shipping a contested title with no item chosen publishes, warning and naming it" \
    || bad "published without warning about the items: $(tail -3 "$WORK/err.log")"
  grep -q "data/wikidata-item-decisions.json" "$WORK/err.log" \
    && ok "and the warning points at the decisions file" \
    || bad "the item warning did not name the decisions file"
else
  bad "a contested title with no item chosen refused the whole publish: $(tail -3 "$WORK/err.log")"
fi
teardown

setup
write_meta
publish_baseline
set_item_record null
if run_publish; then
  bad "a store with no wikidataItems record published anyway"
else
  grep -q "records no wikidataItems" "$WORK/err.log" \
    && ok "a store that does not say how many titles lack an item is refused" \
    || bad "refused, but not for the missing record: $(tail -3 "$WORK/err.log")"
fi
teardown

# --- award ceremony merges: a stale entry, another list, no record -----------------------------------------
#
# data/award-ceremony-merges.json joins bodies Wikidata splits across an organisation and its "Awards"
# group. An entry whose ceremony no title names any more fixes a split that has moved.

# `$1` is merged into the stamped awardMerges record; `null` removes it.
set_merge_record() {
  python3 - "$DIR/dataset.meta.json" "$1" <<'PY'
import json, sys
meta = json.load(open(sys.argv[1]))
record = json.loads(sys.argv[2])
if record is None:
    meta.pop("awardMerges")
else:
    meta["awardMerges"].update(record)
json.dump(meta, open(sys.argv[1], "w"))
PY
}

setup
write_meta
publish_baseline
set_merge_record '{"stale": ["Q81565646"]}'
if run_publish; then
  grep -q "warning: 1 merge(s) in .*award-ceremony-merges.json name a ceremony no title does" "$WORK/err.log" \
    && grep -q "Q81565646" "$WORK/err.log" \
    && ok "a stale award ceremony merge publishes, warning and naming it" \
    || bad "published without warning about the stale merge: $(tail -3 "$WORK/err.log")"
else
  bad "a stale award ceremony merge refused the whole publish: $(tail -3 "$WORK/err.log")"
fi
teardown

setup
write_meta
publish_baseline
set_merge_record '{"sha256": "0000"}'
if run_publish; then
  bad "a store built from another award merge list published anyway"
else
  grep -q "merges other than the committed" "$WORK/err.log" \
    && ok "a store built from another award merge list is refused" \
    || bad "refused, but not for the list: $(tail -3 "$WORK/err.log")"
fi
teardown

setup
write_meta
publish_baseline
set_merge_record null
if run_publish; then
  bad "a store with no awardMerges record published anyway"
else
  grep -q "records no awardMerges" "$WORK/err.log" \
    && ok "a store that does not say which award merges it applied is refused" \
    || bad "refused, but not for the missing record: $(tail -3 "$WORK/err.log")"
fi
teardown

# --- publishing what a --check passed elsewhere (oxyc/den-dataset#27) ------------------------------------
#
# The daily job ends at `--check` and uploads the store, manifest and `checked.json`; CI publishes those
# exact bytes with `--checked --keyless`. The legacy checked path remains covered too. Run once, not per
# mode: `--checked` is its own entry.

if [ "${DEN_PUBLISH_VIA:-script}" = "script" ]; then
  # A checked artifact: the check run in $DIR, its four files copied to $WORK/artifact.
  checked_artifact() {
    mkdir -p "$DIR/published"
    [ -f "$PUBLISHED_META" ] && cp "$PUBLISHED_META" "$DIR/published/dataset.meta.json"
    PATH="$BIN:$PATH" bash "$PUBLISH" "$DIR" --check > "$WORK/check.log" 2>&1 \
      || { bad "the check refused the fixture: $(tail -3 "$WORK/check.log")"; return 1; }
    ARTIFACT="$WORK/artifact"
    mkdir -p "$ARTIFACT"
    cp "$DIR"/den-*.store "$DIR/embed-canary.json" "$DIR/dataset.meta.json" "$DIR/checked.json" "$ARTIFACT/"
    cp -R "$DIR/bundle" "$ARTIFACT/"
  }
  run_checked() { PATH="$BIN:$PATH" bash "$PUBLISH" "$ARTIFACT" --checked > "$WORK/out.log" 2> "$WORK/err.log"; }
  run_checked_keyless() { PATH="$BIN:$PATH" bash "$PUBLISH" "$ARTIFACT" --checked --keyless > "$WORK/out.log" 2> "$WORK/err.log"; }

  setup
  write_meta
  publish_baseline
  if checked_artifact && run_checked; then
    [ "$(tr '\n' ' ' < "$UPLOADS")" = "den-aaaaaaaaaaaa.store embed-canary.json dataset.meta.json " ] \
      && ok "--checked publishes the store, canary and meta the check passed, meta last" \
      || bad "--checked uploaded $(tr '\n' ' ' < "$UPLOADS")"
    signature_verifies "$ARTIFACT/dataset.meta.json" \
      && ok "…signed" || bad "--checked published an unsigned or unverifiable meta"
    grep -qx facts.json "$UPLOADS.corpus-aaaaaaaaaaaa" 2>/dev/null \
      && ok "…with the bundle the check gathered" || bad "--checked published no bundle"
    grep -q "quality gate: run by the check" "$WORK/out.log" \
      && ok "…and says which gates the check ran rather than skipping them in silence" \
      || bad "--checked did not say the quality gate ran in the check"
  else
    bad "--checked refused a checked artifact: $(tail -3 "$WORK/err.log")"
  fi
  teardown

  # Cancellation is distinct from a reported transport failure: terminate the real publisher process
  # immediately after the immutable proof becomes durable, before it can upload the fixed pointer.
  setup
  write_meta
  publish_baseline
  if checked_artifact; then
    cp "$PUBLISHED_META" "$RELEASE_ASSETS/dataset.meta.json"
    old_sha="$(shasum -a 256 "$PUBLISHED_META" | cut -d' ' -f1)"
    old_proof="dataset.meta.json.sha256-$old_sha.bundle"
    printf '%s\n%s\n%s\n' "$old_sha" \
      "https://github.com/oxyc/den-dataset/.github/workflows/daily.yml@refs/heads/main" \
      "https://token.actions.githubusercontent.com" > "$RELEASE_ASSETS/$old_proof"
    cancelled_rc=0
    FAKE_CANCEL_AFTER_UPLOAD=proof run_checked_keyless || cancelled_rc=$?
    new_proofs="$(find "$RELEASE_ASSETS" -name 'dataset.meta.json.sha256-*.bundle' -size +0c | wc -l | tr -d ' ')"
    if [ "$cancelled_rc" -ne 0 ] && [ "$new_proofs" -eq 2 ] && \
       cmp -s "$PUBLISHED_META" "$RELEASE_ASSETS/dataset.meta.json" && \
       ! grep -qx dataset.meta.json "$UPLOADS" && \
       PATH="$BIN:$PATH" "$BIN/cosign" verify-blob --bundle "$RELEASE_ASSETS/$old_proof" \
         --certificate-identity "https://github.com/oxyc/den-dataset/.github/workflows/daily.yml@refs/heads/main" \
         --certificate-oidc-issuer "https://token.actions.githubusercontent.com" "$RELEASE_ASSETS/dataset.meta.json"; then
      ok "cancellation after durable proof upload leaves the old visible pair coherent"
    else
      bad "proof-to-pointer cancellation did not preserve the old pair (rc=$cancelled_rc proofs=$new_proofs)"
    fi
  fi
  teardown

  # Two independently checked generations may overlap outside the serialized daily workflow (for
  # example, an operator retry). Hold both at the pointer boundary, then let the stateful transport commit
  # each. Every observed pointer must already have its own byte-bound immutable proof, regardless of which
  # writer wins last.
  setup
  write_meta
  publish_baseline
  if checked_artifact; then
    artifact_a="$WORK/artifact-a"
    mv "$ARTIFACT" "$artifact_a"
    write_meta
    python3 - "$DIR/dataset.meta.json" <<'PY'
import json, sys
path = sys.argv[1]
meta = json.load(open(path))
meta["publicationFixture"] = "concurrent-b"
json.dump(meta, open(path, "w"), indent=1)
PY
    rm -rf "$WORK/artifact"
    if checked_artifact; then
      artifact_b="$ARTIFACT"
      FAKE_MANIFEST_BARRIER=2 FAKE_REQUIRE_COMMIT_PROOF=1 PATH="$BIN:$PATH" \
        bash "$PUBLISH" "$artifact_a" --checked --keyless > "$WORK/concurrent-a.out" 2> "$WORK/concurrent-a.err" &
      pid_a=$!
      FAKE_MANIFEST_BARRIER=2 FAKE_REQUIRE_COMMIT_PROOF=1 PATH="$BIN:$PATH" \
        bash "$PUBLISH" "$artifact_b" --checked --keyless > "$WORK/concurrent-b.out" 2> "$WORK/concurrent-b.err" &
      pid_b=$!
      rc_a=0; wait "$pid_a" || rc_a=$?
      rc_b=0; wait "$pid_b" || rc_b=$?
      committed="$(grep -c '^coherent ' "$COMMIT_OBSERVATIONS" || true)"
      mismatched="$(grep -c '^mismatch ' "$COMMIT_OBSERVATIONS" || true)"
      live_sha="$(shasum -a 256 "$RELEASE_ASSETS/dataset.meta.json" | cut -d' ' -f1)"
      live_proof="$RELEASE_ASSETS/dataset.meta.json.sha256-$live_sha.bundle"
      if [ "$rc_a" -eq 0 ] && [ "$rc_b" -eq 0 ] && [ "$committed" -eq 2 ] && \
         [ "$mismatched" -eq 0 ] && [ -f "$live_proof" ] && \
         [ "$(sed -n '1p' "$live_proof")" = "$live_sha" ]; then
        ok "concurrent publications expose only complete byte-bound manifest/proof generations"
      else
        bad "concurrent publications diverged (a=$rc_a b=$rc_b coherent=$committed mismatch=$mismatched)"
      fi
    fi
  fi
  teardown

  setup
  write_meta
  publish_baseline
  if checked_artifact && run_checked_keyless; then
    proof="dataset.meta.json.sha256-$(shasum -a 256 "$ARTIFACT/dataset.meta.json" | cut -d' ' -f1).bundle"
    [ "$(tr '\n' ' ' < "$UPLOADS")" = "den-aaaaaaaaaaaa.store embed-canary.json $proof dataset.meta.json " ] \
      && ok "--checked --keyless publishes the store, canary, workflow bundle, then meta" \
      || bad "--checked --keyless uploaded $(tr '\n' ' ' < "$UPLOADS")"
    [ -s "$ARTIFACT/$proof" ] \
      && ok "…keeps the verified Sigstore bundle beside the meta" \
      || bad "--checked --keyless produced no bundle"
    : > "$UPLOADS"
    if run_checked_keyless && [ "$(tr '\n' ' ' < "$UPLOADS")" = "den-aaaaaaaaaaaa.store embed-canary.json dataset.meta.json " ]; then
      ok "…reuses an identical immutable proof without replacing it"
    else
      bad "--checked --keyless did not idempotently reuse its immutable proof"
    fi
    printf 'collision\n' > "$RELEASE_ASSETS/$proof"
    : > "$UPLOADS"
    if run_checked_keyless; then
      bad "--checked --keyless replaced a conflicting immutable proof"
    elif ! grep -qx dataset.meta.json "$UPLOADS"; then
      ok "…refuses an immutable proof collision before the manifest commit"
    else
      bad "immutable proof collision still committed the manifest"
    fi
  else
    bad "--checked --keyless refused a checked artifact: $(tail -3 "$WORK/err.log")"
  fi
  teardown

  # A client-side failure can follow a server-side success. The immutable uploader must observe and
  # byte-compare that durable asset instead of blindly replacing it or reporting a false failure.
  setup
  write_meta
  publish_baseline
  if checked_artifact; then
    ambiguous_rc=0
    FAKE_AMBIGUOUS_UPLOAD=proof run_checked_keyless || ambiguous_rc=$?
    proof_count="$(find "$RELEASE_ASSETS" -name 'dataset.meta.json.sha256-*.bundle' -size +0c | wc -l | tr -d ' ')"
    meta_count="$(grep -xc dataset.meta.json "$UPLOADS" || true)"
    if [ "$ambiguous_rc" -eq 0 ] && [ "$proof_count" -eq 1 ] && [ "$meta_count" -eq 1 ]; then
      ok "an immutable proof upload that lands but reports failure converges safely"
    else
      bad "an ambiguous immutable proof upload did not converge (rc=$ambiguous_rc proofs=$proof_count commits=$meta_count; $(tail -1 "$WORK/err.log"))"
    fi
  fi
  teardown

  # The fixed manifest is the only pointer. Exhausting its retries after the new proof lands must leave
  # the previously visible manifest paired with its own digest-addressed proof.
  setup
  write_meta
  publish_baseline
  if checked_artifact; then
    cp "$PUBLISHED_META" "$RELEASE_ASSETS/dataset.meta.json"
    old_sha="$(shasum -a 256 "$PUBLISHED_META" | cut -d' ' -f1)"
    old_proof="dataset.meta.json.sha256-$old_sha.bundle"
    printf '%s\n%s\n%s\n' "$old_sha" \
      "https://github.com/oxyc/den-dataset/.github/workflows/daily.yml@refs/heads/main" \
      "https://token.actions.githubusercontent.com" > "$RELEASE_ASSETS/$old_proof"
    if FAKE_FAIL_UPLOAD=dataset.meta.json run_checked_keyless; then
      bad "a simulated manifest commit failure reported success"
    elif cmp -s "$PUBLISHED_META" "$RELEASE_ASSETS/dataset.meta.json" && \
         PATH="$BIN:$PATH" "$BIN/cosign" verify-blob --bundle "$RELEASE_ASSETS/$old_proof" \
           --certificate-identity "https://github.com/oxyc/den-dataset/.github/workflows/daily.yml@refs/heads/main" \
           --certificate-oidc-issuer "https://token.actions.githubusercontent.com" "$RELEASE_ASSETS/dataset.meta.json"; then
      ok "a failed manifest commit leaves the old manifest and old proof coherent"
    else
      bad "a failed manifest commit broke the visible old manifest/proof pair"
    fi
  fi
  teardown

  setup
  write_meta
  publish_baseline
  if checked_artifact; then
    if FAKE_COSIGN_IDENTITY="https://github.com/oxyc/den-dataset/.github/workflows/fork.yml@refs/heads/main" run_checked_keyless; then
      bad "--keyless published a proof from the wrong workflow identity"
    else
      [ ! -s "$UPLOADS" ] \
        && ok "--keyless refuses a wrong workflow identity before uploading anything" \
        || bad "--keyless uploaded assets before refusing the wrong identity"
    fi
  fi
  teardown

  for tamper in store meta corrections record bundle; do
    setup
    write_meta
    publish_baseline
    if checked_artifact; then
      case "$tamper" in
        store)  printf 'x' >> "$ARTIFACT"/den-*.store ;;
        meta)   python3 - "$ARTIFACT/dataset.meta.json" <<'PY'
import json, sys
meta = json.load(open(sys.argv[1])); meta["datasetVersion"] = "bbbbbbbbbbbb"; json.dump(meta, open(sys.argv[1], "w"))
PY
                ;;
        corrections) python3 - "$ARTIFACT" <<'PY'
import hashlib, json, os, sys
d = sys.argv[1]
meta_path, checked_path = os.path.join(d, "dataset.meta.json"), os.path.join(d, "checked.json")
meta = json.load(open(meta_path))
meta["sourceCorrections"] = [{"correctionDigestSha256": "0" * 64, "applyBatch": 1,
                              "proofs": {"vector": "1" * 64},
                              "nativeArtifacts": {"vector": "2" * 64}}]
json.dump(meta, open(meta_path, "w"))
checked = json.load(open(checked_path))
# Even recomputing the outer manifest digest cannot change which correction map the check witnessed.
checked["metaSha256"] = hashlib.sha256(open(meta_path, "rb").read()).hexdigest()
json.dump(checked, open(checked_path, "w"))
PY
                ;;
        record) rm "$ARTIFACT/checked.json" ;;
        bundle) printf 'x' >> "$ARTIFACT/bundle/facts.json" ;;
      esac
      if run_checked; then
        bad "--checked published an artifact whose $tamper changed after the check"
      else
        grep -qE "not the bytes the check passed|no checked.json|sourceCorrections is not" "$WORK/err.log" \
          && ok "--checked refuses an artifact whose $tamper is not what the check passed" \
          || bad "refused, but not for the $tamper: $(tail -3 "$WORK/err.log")"
      fi
      [ ! -s "$UPLOADS" ] && ok "…and uploads nothing" || bad "it uploaded $(wc -l < "$UPLOADS") asset(s)"
    fi
    teardown
  done

  # The release moved after the check: a later generation with more records went live. The comparison
  # against the release as it is NOW still refuses the shrink.
  setup
  write_meta
  if checked_artifact; then
    write_meta aaaaaaaaaaab 20
    publish_baseline
    if run_checked; then
      bad "--checked published a store with fewer records than the release carries now"
    else
      grep -q "would lose records" "$WORK/err.log" \
        && ok "--checked compares against the release as it is at publish time, not at check time" \
        || bad "refused, but not for the shrink: $(tail -3 "$WORK/err.log")"
    fi
  fi
  teardown
fi

echo ""
echo "$pass passed, $fail failed"
[ "$fail" -eq 0 ]
