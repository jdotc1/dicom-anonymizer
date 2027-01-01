# Canary survey and policy-table lint

Test-only tooling. It changes no engine behavior, policy table or policy version, and it is run by hand
(never from an automatic job). All data is synthetic and in memory.

## Canary survey

`tests/canary_survey.py` plants a unique canary value in every attribute of each class (named identity,
free-text, date, RT-descriptor, UID, binary and retained-by-design attributes; private blocks; an unknown
public tag; curve data; and every text-capable attribute of the public dictionary from group 0008 up), at
three nesting depths. It runs `clean()` once and classifies each canary by comparing the value that comes
back with the value that went in. It also asks `audit_dataset()` whether it would have flagged the raw
canary.

The answer key, `tests/canary_answer_key.py`, is written by hand from the retention contract and does not
import the engine or its tables. It holds its own complete list of the retained text attributes, a second
entry of the engine's `RETAINED_TEXT_TAGS`. The survey emits a deterministic tab-separated table
(`python -B canary_survey.py` from `tests/`): tag, keyword, VR, class, observed action per depth,
whether the audit sees the raw value, and a verdict.

With pydicom 3.0.2:

- Across the whole dictionary exactly the 55 listed text attributes keep their value, at every depth.
  Age (AS) and coded or numeric values are not part of this survey.
- The audit sees the raw canary for everything that is not retained.
- `tests/canary_known_gaps.py`, the place to record a gap by tag and keyword, is empty.

An entry lost from a removal table does not leak a short-text value, because text that is not listed as
retained is emptied. A wrong entry in `RETAINED_TEXT_TAGS` does leak, and the audit reads the same list;
the hand-written key is what detects it.

`tests/canary_fixtures.py` builds minimal RT Plan, RT Dose, RT Image, treatment record, Spatial
Registration, Segmentation, PT, RT Structure Set and CT objects with consistent UID chains.
`tests/test_canary_chains.py` checks that in-batch references follow the remapped targets and that
references to objects outside the batch receive fresh, consistent UIDs.

## Policy-table lint

`tests/test_policy_lint.py` (helpers in `tests/policy_lint.py`) checks that every `REMOVE_KEYS` keyword
resolves, that each numeric tag comment matches the dictionary keyword (or sits in an explicit allowlist),
that no tag is in both numeric removal tables, that there are no duplicate literal entries, and that the six
dictionary-unknown numeric tags and the redundant `REMOVE_KEYS` entries are exactly the pinned lists.
Every entry of `RETAINED_TEXT_TAGS` and `RETAINED_BINARY_TAGS` must resolve, carry its keyword as the
comment, have a text or binary VR respectively, and be neither in a removal table nor in group 0010. The
lint also pins `engine/policy/mri-physical-v1.json` to the Python sidecar policy; the Python object stays
the source. Run it once per policy change.
