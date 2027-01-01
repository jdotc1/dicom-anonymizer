"""Known retention gaps found by the canary survey (names and tags only; no values).

A gap is an attribute the hand-written answer key expects not to survive but that the engine retains.
There are none. The survey test pins these lists to pydicom 3.0.2, so a gap that opens shows up as a
test failure; recording one here instead of closing it needs a deliberate edit of this file.
"""

# Survey gaps: (tag, keyword) for text-capable dictionary attributes.
KNOWN_GAPS = ()

# Named answer-key attributes that fail their expectation: (tag, keyword).
KNOWN_NAMED_VIOLATIONS = ()
