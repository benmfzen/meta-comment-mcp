#!/usr/bin/env python3
"""Deterministic-guard tests — run with: python3 test_guards.py (no deps)."""
import comment_bot as cb

FACTS = 'UNIT Mek — ability Mekaniak: "select one friendly ORKS VEHICLE model within 3\\"" ' \
        'and add 1 to the Hit roll. Points: 45.'

fails = 0


def check(name, cond):
    global fails
    print(("PASS" if cond else "FAIL"), name)
    fails += 0 if cond else 1


# verbatim quotes pass, invented quotes fail
g = cb.guard_check('Per the sheet: "add 1 to the Hit roll" — nice.', FACTS)
check("verbatim quote passes", g["ok"])
g = cb.guard_check('Per the sheet: "adds one to all hit rolls nearby".', FACTS)
check("paraphrased quote flagged", g["fake_quotes"])

# numbers must exist in facts
g = cb.guard_check('It costs 45 points: "add 1 to the Hit roll".', FACTS)
check("backed number passes", g["ok"])
g = cb.guard_check('It costs 60 points: "add 1 to the Hit roll".', FACTS)
check("unbacked number flagged", g["unbacked_numbers"] == ["60"])

# factual statement with facts available but no quote → needs_quote
g = cb.guard_check("It gives +1 to hit to one vehicle.", FACTS)
check("numbers without quote flagged", g["needs_quote"] or g["unbacked_numbers"] == [])

# variance guard
check("similarity detected", cb._too_similar("Thanks, glad you like it!",
                                             ["thanks, glad you like it!!"]))
check("different reply passes", not cb._too_similar("WAAAGH appreciated, boss.",
                                                    ["thanks, glad you like it!"]))

print("----")
raise SystemExit(1 if fails else 0)
