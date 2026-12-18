"""Guards the graduation-window override in classifier.py and the parser in grad_window.py.

The fixtures are the 14 graduation-date rejections stored in the 60 days to
2026-12-17: each row's own graduation sentences and the reason the model gave.
Eight were inside the posting's window and must be undone; five were right and
must stand; one posting states two different windows and must go to review.

Run:  cd scraper && python test_grad_window.py
"""

import sys

import classifier as C
import grad_window as G

_pass = _fail = 0


def check(name, cond, detail=""):
    global _pass, _fail
    if cond:
        _pass += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        print(f"  FAIL  {name}{f' — {detail}' if detail else ''}")


def run(desc, reason, tier="INELIGIBLE", **extra):
    result = {"tier": tier, "reason": reason, **extra}
    return C._apply_grad_window_override({"id": "t", "description": desc}, result)


# (company, the posting's graduation sentences, the model's reason, expected outcome)
# Outcome: "flip" -> APPLY_CAVEAT Overridden, "stand" -> INELIGIBLE, "review" -> APPLY_CAVEAT Review.
REAL = [
    ("SWBC", "Expected graduation date of December 2025 or later. Eligible to work in the United States.",
     "Expected graduation December 2025 or later; you graduate December 2027.", "flip"),
    ("WSP", "Actively enrolled in an accredited Planning program with an anticipated graduation date of "
            "August 2027 or later. Preferred: Masters or PhD program with an anticipated graduation date "
            "of August 2027 or later.",
     "Requires graduation August 2027 or later; you graduate December 2027.", "flip"),
    ("Total Quality Logistics", "What you need: Current student graduating between December 2027 – May 2028 "
                                "Pursuing a degree in a related field",
     "Requires graduation December 2027–May 2028; you graduate December 2027 and are not visa-sponsorable "
     "(you are a US citizen, but posting explicitly excludes all visa categories).", "flip"),
    ("Orlin Circle", "* Expected graduation date is December 2026 or beyond. * Must be enrolled full-time",
     "Expected graduation December 2026 or beyond; you graduate December 2027.", "flip"),
    ("Belenor", "Expected graduation date is December 2026 or beyond. Must be enrolled",
     "Expected graduation December 2026 or beyond; you graduate December 2027.", "flip"),
    ("Archer", "Expected graduation date of September 2027 or later. Demonstrated analytical skills.",
     "Expected graduation September 2027 or later; you graduate December 2027.", "flip"),
    ("American Family", "Must be in student status at an accredited 4-year college or university during the "
                        "internship, graduating August 2027 or later. Must be pursuing a Bachelors.",
     "Requires graduation August 2027 or later; you graduate December 2027.", "flip"),
    # The posting says "by Spring 2029"; the model read it as "or later". Disagreement goes to review.
    ("BioSpace", "Currently pursuing a bachelor's degree with plans to graduate by Spring 2029. "
                 "Stretch your skills through apprenticeships, internships, graduate programs.",
     "Graduation window: requires Spring 2029 or later; you graduate December 2027.", "review"),
    ("Motorola", "with a graduation date on or after December 2026. Must be pursuing a Bachelor's Degree "
                 "with a graduation date of May 2028 or later.",
     "Graduation requirement: May 2028 or later; you graduate December 2027.", "review"),
    ("Faurecia", "participate in rotational development up to point of graduation. 3.8 GPA "
                 "Graduation date of 2029 or later Pursuing a Bachelor's",
     "Graduation date requirement: posting specifies 2029 or later; you graduate December 2027.", "stand"),
    ("Tucson CEO", "related discipline with an ideal graduation date of May 2030 or later. Maintain the GPA "
                   "required for graduation by the college or university",
     "Requires graduation date May 2030 or later; candidate graduates December 2027.", "stand"),
    ("Tucson Revenue", "with an expected graduation date of May 2028 or later. Maintain the minimum GPA "
                       "required for graduation by the college or university.",
     "Expected graduation May 2028 or later; you graduate December 2027.", "stand"),
    ("Baird CI", "or related degree Anticipated graduation date of May 2028 or later Strong verbal skills",
     "Anticipated graduation May 2028 or later; you graduate December 2027.", "stand"),
    ("Baird BT", "or related degree Anticipated graduation date of May 2028 or later Completed coursework",
     "Anticipated graduation May 2028 or later; you graduate December 2027.", "stand"),
]

print("\n-- the 14 real graduation-date rejections --")
for company, desc, reason, want in REAL:
    out = run(desc, reason)
    got = ("stand" if out["tier"] == "INELIGIBLE"
           else "flip" if out["reason"].startswith("Overridden") else "review")
    check(f"{company}: {want}", got == want, f"got {got}: {out['reason']}")
    if got != "stand":
        check(f"{company}: never raised to APPLY", out["tier"] == "APPLY_CAVEAT")

print("\n-- parser shapes --")
cases = [
    ("Expected graduation date of December 2025 or later", G.Window((2025, 12), None)),
    ("graduation date on or after December 2026", G.Window((2026, 12), None)),
    ("graduating between December 2027 – May 2028", G.Window((2027, 12), (2028, 5))),
    ("graduating between Dec 2027 and May 2028", G.Window((2027, 12), (2028, 5))),
    ("plans to graduate by Spring 2029", G.Window(None, (2029, 5))),
    ("graduate no later than June 2027", G.Window(None, (2027, 6))),
    ("Graduation date of 2029 or later", G.Window((2029, 1), None)),
    ("graduating Spring '28 or later", G.Window((2028, 5), None)),
    ("graduating Fall 2027 or earlier", G.Window(None, (2027, 12))),
]
for text, want in cases:
    got = G.parse_window(text)
    check(f"parse: {text}", got == want, f"got {got}")

check("a bare date with no qualifier is not read", G.parse_window("graduating in May 2027") is None)
check("no date at all", G.parse_window("Maintain the GPA required for graduation") is None)
check("fits: inside an open window", G.fits(G.Window((2025, 12), None)))
check("fits: on the window's first month", G.fits(G.Window((2027, 12), (2028, 5))))
check("fits: after a 'by' window", not G.fits(G.Window(None, (2027, 6))))
check("reason: the candidate's own date is cut",
      G.reason_window("Requires May 2028 or later; you graduate December 2027.") == G.Window((2028, 5), None))

print("\n-- what the override must leave alone --")
out = run("Expected graduation date of December 2025 or later.",
          "Requires an MS degree; expected graduation December 2025 or later.")
check("a second hard block in the reason stands", out["tier"] == "INELIGIBLE")
out = run("Expected graduation date of December 2025 or later.",
          "Expected graduation December 2025 or later.", hard_ineligible=True)
check("a deterministic rejection stands", out["tier"] == "INELIGIBLE")
out = run("Expected graduation date of December 2025 or later.",
          "Expected graduation December 2025 or later.", tier="APPLY")
check("an APPLY is untouched", out["tier"] == "APPLY" and out["reason"].startswith("Expected"))
out = run("Expected graduation date of May 2027 or later.",
          "Graduation window: requires Oct 2027 or later; you finish Dec 2027 (eligible), but role is "
          "ASIC/hardware network engineering, not software engineering.")
check("a 'not software' second reason stands", out["tier"] == "INELIGIBLE")
out = run("Freshmen only, graduating 2029 - 2030. Sophomores graduating Spring 2029 - 2030 also welcome.",
          "Freshmen/sophomores only (graduating 2029–2030); candidate graduates December 2027.")
check("two windows that both exclude December 2027 stand", out["tier"] == "INELIGIBLE", out["reason"])
for reason in ["Restricted to current high school students graduating in 2027 or later; candidate is a rising senior.",
               "Requires junior status by Fall 2027; candidate is rising senior (graduating December 2027).",
               "Targets Class of 2029–2030 (first- and second-year undergrads); you graduate December 2027."]:
    out = run("Students graduating in 2027 or later.", reason)
    check(f"a class-year rule stands: {reason[:40]}", out["tier"] == "INELIGIBLE")
out = run("Requires a graduate-level program.", "Graduate students only.")
check("a reason that cites no window is untouched", out["tier"] == "INELIGIBLE")
out = run("", "Expected graduation December 2025 or later; you graduate December 2027.")
check("no description goes to review",
      out["tier"] == "APPLY_CAVEAT" and out["reason"].startswith("Review"), out["reason"])

print(f"\n{_pass} passed, {_fail} failed")
sys.exit(1 if _fail else 0)
