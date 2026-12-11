#!/bin/sh
# Writes the build provenance of the RUML CLI and collects the licence files of every crate compiled into it.
# Runs inside the Rust build stage of backend/Dockerfile, after `cargo build --release --locked --offline`.
#
#   build-provenance.sh <binary> <out-dir>        env: RUST_TOOLCHAIN (image reference with digest), CARGO_HOME
#
# Output: <out>/ruml-cli, <out>/ruml-cli.provenance.json (schema odos-ruml-engine-provenance/1, read and checked by
# odos.validation.ruml.engine), <out>/licenses/<crate>-<version>/ (LICENSE*, COPYING*, NOTICE*, COPYRIGHT* as each crate ships them),
# <out>/licenses/rust-std-<version>/ (the statically linked Rust standard library) and <out>/LICENSING.txt (the open licensing status).
set -eu
BIN=$1 OUT=$2
: "${RUST_TOOLCHAIN:?RUST_TOOLCHAIN (the build image reference) must be set}"
mkdir -p "$OUT/licenses"
cp "$BIN" "$OUT/ruml-cli"

sha() { sha256sum "$1" | cut -d' ' -f1; }
lock_field() {  # lock_field <crate> <field>: a field of the crate's [[package]] block in Cargo.lock
  awk -v n="$1" -v f="$2" '/^\[\[package\]\]/{p=0} $0=="name = \""n"\""{p=1} p && $1==f{gsub(/"/,"",$3); print $3; exit}' Cargo.lock
}
rustc_field() { rustc -vV | sed -n "s/^$1: //p"; }
TARGET=$(rustc_field host)
SOURCE=$(find Cargo.toml Cargo.lock src -type f | LC_ALL=C sort | xargs sha256sum | sha256sum | cut -d' ' -f1)
IMAGE=${RUST_TOOLCHAIN%@*}
DIGEST=${RUST_TOOLCHAIN#*@}
[ "$DIGEST" != "$RUST_TOOLCHAIN" ] || { echo "RUST_TOOLCHAIN must be pinned by digest: $RUST_TOOLCHAIN" >&2; exit 1; }

# licence files of the crates compiled for this target (normal dependencies, procedural macros included, as cargo resolves them offline)
REG=$(ls -d "$CARGO_HOME"/registry/src/*/ | head -1)
cargo tree --locked --offline --target "$TARGET" -e normal --prefix none --format '{p}' \
  | sed 's/ (\*)$//; s/ (proc-macro)$//' | awk '{print $1"-"substr($2,2)}' | LC_ALL=C sort -u | while read -r crate; do
    case $crate in ruml-cli-*) continue ;; esac
    mkdir -p "$OUT/licenses/$crate"
    find "$REG$crate" -maxdepth 1 -type f \( -iname 'licen[cs]e*' -o -iname 'copying*' -o -iname 'notice*' -o -iname 'copyright*' -o -iname 'unlicense*' \) \
      -exec cp {} "$OUT/licenses/$crate/" \;
  done
CRATES=$(ls "$OUT/licenses" | wc -l)

# the Rust standard library, statically linked into the binary: its copyright file and the licence texts it names
STD="$OUT/licenses/rust-std-$(rustc -V | cut -d' ' -f2)"
mkdir -p "$STD"
for f in COPYRIGHT-library.html licenses/Apache-2.0.txt licenses/MIT.txt licenses/Unicode-3.0.txt licenses/BSD-2-Clause.txt; do
  cp "$(rustc --print sysroot)/share/doc/rust/$f" "$STD/"
done

cat > "$OUT/LICENSING.txt" <<'TXT'
ODOS RUML CLI - EXPERIMENTAL, NOT FOR DISTRIBUTION

ruml-cli is ODOS's JSON-lines wrapper (MIT, The AMOS Projects) around the unmodified third-party crate ruml-parser 0.3.0.
Its licensing is not resolved, so this binary and any image containing it must not be pushed, published or passed on:

  B1  The MIT notice of ruml-parser 0.3.0 (licenses/ruml-parser-0.3.0/LICENSE) names Microsoft Corporation as copyright holder,
      although the crate is published by its individual author; the actual copyright holder is unconfirmed.
  B2  ruml-parser compiles in three JSON schemas of the RUML project (Law-as-Code-Institute/ruml, tag v1.0.0): Apache-2.0,
      Copyright 2026 Rulemapping Group GmbH.
  B3  "RUML" is a trademark of Rulemapping Group GmbH; the licences do not grant rights to it.

licenses/ holds the licence files exactly as each compiled crate ships them, and those of the Rust standard library. Four crates
ship none (jsonschema-regex, jsonschema-value, uuid-simd, vsimd); the full, checked notices of every crate, including the upstream
texts of these four and of the embedded RUML schemas, are in the ODOS repository: frontend/notices (THIRD-PARTY-NOTICES on the
Legal Notices page). Status and plan: Documentation/ruml-validation.md §10. Not legal advice.
TXT

cat > "$OUT/ruml-cli.provenance.json" <<JSON
{
  "schema": "odos-ruml-engine-provenance/1",
  "binary": "ruml-cli",
  "binarySha256": "$(sha "$OUT/ruml-cli")",
  "cli": {"name": "ruml-cli", "version": "$(lock_field ruml-cli version)", "sourceSha256": "$SOURCE", "cargoLockSha256": "$(sha Cargo.lock)"},
  "engine": {"crate": "ruml-parser", "version": "$(lock_field ruml-parser version)", "checksum": "$(lock_field ruml-parser checksum)"},
  "toolchain": {"image": "$IMAGE", "imageDigest": "$DIGEST", "rustc": "$(rustc -V)", "cargo": "$(cargo -V)", "target": "$TARGET"},
  "build": {"command": "cargo build --release --locked --offline", "workdir": "$(pwd)", "targetDir": "${CARGO_TARGET_DIR:-target}"},
  "compiledCrates": $CRATES,
  "distribution": "not permitted: the copyright notice of ruml-parser 0.3.0 is unresolved (Documentation/ruml-validation.md §10, B1)"
}
JSON
echo "ruml-cli $(sha "$OUT/ruml-cli") ($TARGET), $CRATES crates with licence files in $OUT/licenses"
