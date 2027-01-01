# Third-party notices

The project source license is in LICENSE. That license does not replace dependency licenses or grant rights to third-party trademarks.

## pydicom

The Python engine depends on pydicom 3.0.2. The source-only repository distributes a dependency requirement rather than a vendored copy. The app build copies the installed pydicom package and its complete distribution metadata/license into the app's vendor resources, excluding upstream DICOM test/character-set/palette fixture payloads that the metadata workflow does not use. Preserve those notices whenever redistributing that package.

The upstream license is MIT-based with component-specific exceptions. Review the actual installed version's complete LICENSE and bundled notices; do not replace them with only this summary. Upstream: https://github.com/pydicom/pydicom and https://github.com/pydicom/pydicom/blob/main/LICENSE.

## Lumen

The macOS interface uses Lumen 2.1.3, MIT License, Copyright (c) 2026 Jeffrey Cooney. The app contains its compiled code and resources. Source: https://github.com/jdotc1/Lumen. Its license:

```text
MIT License

Copyright (c) 2026 Jeffrey Cooney

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Bundled Python runtime and Apple development tools

Standalone macOS releases include CPython 3.13.16 from Astral's python-build-standalone release 20261013, target aarch64-apple-darwin. The pinned install-only stripped archive and digest are recorded in `scripts/python-runtime.json`. The Python build scripts/distribution project are at https://github.com/astral-sh/python-build-standalone.

CPython and its compiled dependencies retain their own licenses. Complete upstream license texts extracted from the matching full distribution are preserved in `licenses/python-runtime/` in source and `Contents/Resources/Python-Licenses/` in the app. The runtime also retains its CPython LICENSE.txt and bundled pip/component notices. Inclusion of these notices does not relicense dependencies under the project MIT license. The matching full-distribution URL and digest are recorded alongside the runtime pin.

The runtime is copied without changing Python or dependency code and is signed for the app's distribution. Xcode, SwiftUI, AppKit, Foundation and system symbols are platform/development dependencies; proprietary Apple SDK/framework binaries are not redistributed here.

## Artwork and standards

The app icon is original to this project. Its source is `assets/AppIcon.icon` in the source repository; the image slice in it is drawn by a program and shows no patient. DICOM attribute names/numeric tags are used by the implementation. As a test reference, `tests/ps315_basic_profile_2026e.tsv` holds the tag numbers and action codes of the single-tag rows of DICOM PS3.15 2026e Table E.1-1, with value representations from PS3.6; no conformance archive is redistributed. DICOM is a standards name, not a project endorsement. Contributor submissions must preserve any applicable notices and document third-party origins.
