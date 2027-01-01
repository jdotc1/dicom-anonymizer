#!/bin/bash
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
source "$PROJECT_DIR/toolchain.sh"
# A private folder for each run: the generator refuses an existing one, and the README example has its own.
mkdir -p "$PROJECT_DIR/.synthetic"
RUN_DIR="$(mktemp -d "$PROJECT_DIR/.synthetic/drop.XXXXXX")"
trap 'rm -rf -- "$RUN_DIR"' EXIT
python3 "$PROJECT_DIR/examples/generate_batch.py" --destination "$RUN_DIR/input"
TEST_APP="$PROJECT_DIR/build/DropHandlerTests.app"
mkdir -p "$TEST_APP/Contents/MacOS"
ditto "$PROJECT_DIR/build/DICOM Anonymizer 2.1.app/Contents/Resources" "$TEST_APP/Contents/Resources"
cp "$PROJECT_DIR/build/DICOM Anonymizer 2.1.app/Contents/Info.plist" "$TEST_APP/Contents/Info.plist"
# Test preferences must not share the production store.
/usr/libexec/PlistBuddy -c 'Set :CFBundleIdentifier org.example.dicomanonymizer.synthetic-tests' "$TEST_APP/Contents/Info.plist"
"$SWIFT_COMPILER" "${SWIFT_FLAGS[@]}" -D MODEL_TEST \
  -I "$PROJECT_DIR/build/spm/release" "$PROJECT_DIR"/build/spm/release/Lumen{UI,Tokens}.o \
  "$PROJECT_DIR"/Sources/*.swift "$PROJECT_DIR/UITests/DropHandlerTests.swift" \
  -o "$TEST_APP/Contents/MacOS/DICOMAnonymizer2"
"$TEST_APP/Contents/MacOS/DICOMAnonymizer2" "$RUN_DIR/input" "$RUN_DIR/output"
