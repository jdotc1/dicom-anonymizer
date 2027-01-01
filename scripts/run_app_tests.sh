#!/bin/bash
# One-command runner for the checks of the app's model and views in UITests.
#
# Usage: scripts/run_app_tests.sh [name...]
#   With no arguments it runs every check, four at a time. Names are file names
#   without .swift, for example `scripts/run_app_tests.sh LeaveOutModelTests`.
#
# Each check is compiled with the app source and runs as a command-line program:
# no window opens. Application Support is in a private home. A private home does not
# move preferences, so the checks keep theirs in the system's temporary folder.
# Not included are the checks that need a built app: BundledRuntimeTests and
# DropHandlerTests (test_drop.sh).
#
# Environment:
#   PYTHON              interpreter with pydicom (default: python3)
#   DICOM_TEST_TMPDIR   as in run_tests.sh: used and kept if it is set to an
#                       existing directory, otherwise a private directory is
#                       created and removed. Keeping it makes a second run faster.
# Exit status is 1 if a check fails or does not compile.
set -uo pipefail

SOURCE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
created_root=""
# shellcheck disable=SC2329  # invoked through the EXIT trap
cleanup() {
  if [[ -n "$created_root" && -d "$created_root" ]]; then
    rm -rf -- "$created_root"
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ -n "${DICOM_TEST_TMPDIR:-}" ]]; then
  if [[ ! -d "$DICOM_TEST_TMPDIR" ]]; then
    echo "DICOM_TEST_TMPDIR is set but is not an existing directory: $DICOM_TEST_TMPDIR" >&2
    exit 2
  fi
  ROOT="$(cd "$DICOM_TEST_TMPDIR" && pwd)/app-tests"
else
  created_root="$(mktemp -d "${TMPDIR:-/tmp}/dicom-app-tests.XXXXXX")" || exit 2
  ROOT="$(cd "$created_root" && pwd)"  # TMPDIR ends in a slash, and the app compares paths
fi
DICOM_TEST_PYTHON="$(command -v "${PYTHON:-python3}")" || { echo 'Python was not found. Set PYTHON.' >&2; exit 2; }
export PYTHONDONTWRITEBYTECODE=1
"$DICOM_TEST_PYTHON" -c 'import pydicom' || exit 2

names=()
helpers=()
for file in "$SOURCE_DIR"/UITests/*.swift; do
  name="$(basename "$file" .swift)"
  if ! grep -q '^@main' "$file"; then
    helpers+=("$file")
  elif [[ "$name" != BundledRuntimeTests && "$name" != DropHandlerTests ]]; then
    names+=("$name")
  fi
done
if [[ $# -gt 0 ]]; then
  names=("$@")
fi

mkdir -p "$ROOT/bin" "$ROOT/log" "$ROOT/home" "$ROOT/tmp" "$ROOT/data" || exit 2
# shellcheck disable=SC2034  # toolchain.sh puts the module cache below it
PROJECT_DIR="$ROOT"
# shellcheck source=/dev/null
source "$SOURCE_DIR/toolchain.sh" || exit 2

# Runs one check; the arguments are its name and what the compiler gets besides the check itself.
check() {
  local name="$1" log="$ROOT/log/$1.log" start=$SECONDS
  shift
  if [[ ! -f "$SOURCE_DIR/UITests/$name.swift" ]]; then
    echo "FAIL $name: there is no UITests/$name.swift"
    return 1
  fi
  if ! "$@" "$SOURCE_DIR/UITests/$name.swift" -o "$ROOT/bin/$name" > "$log" 2>&1; then
    echo "FAIL $name: does not compile"
    grep 'error:' "$log" | head -5
    return 1
  fi
  mkdir -p "$ROOT/tmp/$name" "$ROOT/data/$name"
  if ! CFFIXED_USER_HOME="$ROOT/home" TMPDIR="$ROOT/tmp/$name/" DICOM_TEST_TMPDIR="$ROOT/data/$name" DICOM_TEST_ROOT="$ROOT/data/$name" \
      DICOM_TEST_REPOSITORY="$SOURCE_DIR" DICOM_RECORD_WORKER="$SOURCE_DIR/UITests/Fixtures/record_worker.py" \
      "$ROOT/bin/$name" > "$log" 2>&1; then
    echo "FAIL $name"
    tail -n 5 "$log"
    return 1
  fi
  echo "ok   $name: $(grep -c '^PASS' "$log") passed in $((SECONDS - start)) s with compiling"
}
export -f check
export ROOT SOURCE_DIR DICOM_TEST_PYTHON

# The checks link the same Lumen as the app. LUMEN_PRODUCTS may name a folder where it is already built.
products="${LUMEN_PRODUCTS:-}"
if [[ -z "$products" ]]; then
  /usr/bin/xcrun swift build -c release --arch arm64 --package-path "$SOURCE_DIR" --scratch-path "$ROOT/spm" \
    --product DICOMAnonymizer2 > "$ROOT/log/lumen.log" 2>&1 || { tail -n 5 "$ROOT/log/lumen.log"; exit 1; }
  products="$ROOT/spm/release"
fi
ditto "$products/Lumen_LumenUI.bundle" "$ROOT/bin/Lumen_LumenUI.bundle" || exit 1

printf '%s\0' "${names[@]}" | xargs -0 -P 4 -I '{}' bash -c 'check "$@"' _ '{}' \
  "$SWIFT_COMPILER" "${SWIFT_FLAGS[@]}" -D MODEL_TEST \
  -I "$products" "$products/LumenUI.o" "$products/LumenTokens.o" "$SOURCE_DIR"/Sources/*.swift "${helpers[@]}"
status=$?
if [[ $status -eq 0 ]]; then
  echo "All ${#names[@]} checks passed."
else
  echo 'At least one check failed.'
  exit 1
fi
