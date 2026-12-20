"""Guards the graduation-window override in classifier.py and the parser in grad_window.py.

The fixtures are the 14 graduation-date rejections stored in the 60 days to
2026-12-17: each row's own graduation sentences and the reason the model gave.
Eight were inside the posting's window and must be undone; two miss both
December 2027 and the alternative May 2028 and must stand; three accept May 2028
and become "includes May 2028" caveats (policy of 2026-12-18); two state
conflicting windows and must go to review.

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
# Outcome: "flip" -> APPLY_CAVEAT Overridden (inside the window), "alt" -> APPLY_CAVEAT Overridden
# window includes May 2028 (his semester-off date), "near" -> APPLY_CAVEAT Overridden near miss (neither date fits, within
# six months of December 2027), "stand" -> INELIGIBLE, "review" -> APPLY_CAVEAT Review.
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
     # two required sentences, both must be met (independent verification, 2026-12-19): May 2028 is the first date that
     # meets "on or after December 2026" and "May 2028 or later"
     "Graduation requirement: May 2028 or later; you graduate December 2027.", "alt"),
    ("Faurecia", "participate in rotational development up to point of graduation. 3.8 GPA "
                 "Graduation date of 2029 or later Pursuing a Bachelor's",
     "Graduation date requirement: posting specifies 2029 or later; you graduate December 2027.", "stand"),
    ("Tucson CEO", "related discipline with an ideal graduation date of May 2030 or later. Maintain the GPA "
                   "required for graduation by the college or university",
     "Requires graduation date May 2030 or later; candidate graduates December 2027.", "stand"),
    ("Tucson Revenue", "with an expected graduation date of May 2028 or later. Maintain the minimum GPA "
                       "required for graduation by the college or university.",
     "Expected graduation May 2028 or later; you graduate December 2027.", "alt"),
    ("Baird CI", "or related degree Anticipated graduation date of May 2028 or later Strong verbal skills",
     "Anticipated graduation May 2028 or later; you graduate December 2027.", "alt"),
    ("Baird BT", "or related degree Anticipated graduation date of May 2028 or later Completed coursework",
     "Anticipated graduation May 2028 or later; you graduate December 2027.", "alt"),
]

print("\n-- the 14 real graduation-date rejections --")
for company, desc, reason, want in REAL:
    out = run(desc, reason)
    got = ("stand" if out["tier"] == "INELIGIBLE"
           else "near" if out["reason"].endswith("(near miss)")
           else "alt" if "includes May 2028" in out["reason"]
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

check("a date written straight after the graduation word is that month",
      G.parse_window("graduating in May 2027") == G.Window((2027, 5), (2027, 5)))
check("a bare date elsewhere in a graduation clause is not read",
      G.parse_window("graduating with a BS, ideally by the time you have finished 2027 coursework") is None)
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


print("\n-- defect 1: 'undergraduate' and employment dates are not graduation windows --")
check("undergraduate availability sentence states no window",
      G.description_windows("Undergraduate students must be available from May 2027 to August 2027.") == [])
check("parse_window agrees", G.parse_window("Undergraduate students must be available from May 2027 to August 2027.") is None)
check("postgraduate is not a graduation phrase", G.description_windows("Postgraduate study from 2028 to 2030 is a plus.") == [])
check("'graduate students' names a degree level, not a date",
      G.description_windows("Open to graduate students enrolled for Fall 2027.") == [])
check("'graduate program' names a degree level", G.description_windows("Our graduate program starts in June 2027.") == [])
out = run("Undergraduate students must be available from May 2027 to August 2027.",
          "Strong match", tier="APPLY")
check("an APPLY with only an availability sentence is untouched", out["tier"] == "APPLY", out["reason"])

print("\n-- mixed graduation and employment dates in one sentence --")
mixed = [
    ("Open to undergraduates graduating December 2027 or later; the internship runs May 2027 to August 2027.",
     [G.Window((2027, 12), None)]),
    ("Students graduating May 2028 or later, available from June 2027 to August 2027.", [G.Window((2028, 5), None)]),
    ("Applicants should be graduating between May 2028 and December 2028 and available June 2027 to August 2027.",
     [G.Window((2028, 5), (2028, 12))]),
    ("The internship runs from June 2027 to August 2027 for students graduating by May 2028.",
     [G.Window(None, (2028, 5))]),
    ("Expected graduation date: December 2027; internship dates June 2027 - August 2027.",
     [G.Window((2027, 12), (2027, 12))]),
    ("12-week summer internship starting June 2027 for students graduating in 2028.", [G.Window((2028, 1), (2028, 12))]),
]
for text, want in mixed:
    got = G.description_windows(text)
    check(f"mixed: {text[:60]}", got == want, f"got {got}")

print("\n-- defect 2: negation flips the direction --")
neg = [
    ("not graduating before December 2027", G.Window((2027, 12), None)),
    ("You're an undergraduate student, not graduating before June 2027.", G.Window((2027, 6), None)),
    ("Graduation not before May 2028", G.Window((2028, 5), None)),
    ("not graduating after May 2028", G.Window(None, (2028, 5))),
    ("graduating no earlier than May 2028", G.Window((2028, 5), None)),
    ("graduating before June 2027", G.Window(None, (2027, 5))),   # "before" excludes the month itself
]
for text, want in neg:
    got = G.parse_window(text)
    check(f"negation: {text}", got == want, f"got {got}")
out = run("You're an undergraduate college student enrolled in an accredited program, not graduating before June 2027.",
          "Go and Docker; real API work.", tier="APPLY")
check("an APPLY with a 'not before' floor it meets is untouched", out["tier"] == "APPLY", out["reason"])

print("\n-- explicit graduation-year requirements --")
years = [
    ("Class of 2029", G.Window((2029, 1), (2029, 12))),
    ("Class of '29", G.Window((2029, 1), (2029, 12))),
    ("Class of 2029-2030", G.Window((2029, 1), (2030, 12))),
    ("Students must graduate in 2029.", G.Window((2029, 1), (2029, 12))),
    ("Candidates with expected graduation in May 2029.", G.Window((2029, 5), (2029, 5))),
    ("Grad Year: Spring 2028", G.Window((2028, 5), (2028, 5))),
]
for text, want in years:
    got = G.parse_window(text)
    check(f"year: {text}", got == want, f"got {got}")
check("a whole year is described as the year", G.Window((2029, 1), (2029, 12)).describe() == "2029")
check("'Class of' without a year is not a window", G.parse_window("Join the class of interns this summer") is None)

print("\n-- six-month boundaries (inclusive) --")
bounds = [(G.Window((2028, 6), None), 6), (G.Window((2028, 7), None), 7), (G.Window(None, (2027, 6)), 6),
          (G.Window(None, (2027, 5)), 7), (G.Window((2027, 12), None), 0), (G.Window(None, (2027, 12)), 0),
          (G.Window((2028, 5), (2028, 12)), 5)]
for w, n in bounds:
    check(f"months_outside {w.describe()} = {n}", G.months_outside(w) == n, str(G.months_outside(w)))
for desc, reason, want in [
        ("Expected graduation June 2028 or later.", "Requires graduation June 2028 or later", "APPLY_CAVEAT"),
        ("Expected graduation July 2028 or later.", "Requires graduation July 2028 or later", "INELIGIBLE"),
        ("Must graduate no later than June 2027.", "Requires graduation by June 2027", "APPLY_CAVEAT"),
        ("Must graduate no later than May 2027.", "Requires graduation by May 2027", "INELIGIBLE")]:
    out = run(desc, reason + "; you graduate December 2027.")
    check(f"INELIGIBLE boundary: {desc} -> {want}", out["tier"] == want, out["reason"])

print("\n-- APPLY direction --")
gusto = ("Students pursuing a BS and/or MS degree in Computer Science with an expected graduation date "
         "between May 2028 and December 2028.")
out = run(gusto, "Ruby/Rails, TypeScript/React, Python", tier="APPLY")
check("APPLY, window May 2028 meets -> APPLY stands (no confirmation)", out["tier"] == "APPLY", out["reason"])
out = run("Expected graduation date between June 2028 and December 2028.", "Strong match", tier="APPLY")
check("APPLY, window neither date meets -> APPLY_CAVEAT naming the miss",
      out["reason"] == "Graduation window 06/2028 to 12/2028 misses Dec 2027 by 6 months", out["reason"])
out = run("Open to the Class of 2029.", "Python, React", tier="APPLY")
check("APPLY, miss over six months -> APPLY_CAVEAT, never INELIGIBLE", out["tier"] == "APPLY_CAVEAT", out["reason"])
for desc in ["Rising senior graduating in May 2028 or earlier with availability during Summer 2027.",
             "graduation date between May 2027 – December 2027",
             "Expected graduation December 2027 or later.",
             "Currently pursuing a degree in Computer Science.",
             "",
             "Students graduating in December 2027 or May 2028 are welcome.",
             "Graduating May 2028 or later. Graduation date on or after December 2026."]:
    out = run(desc, "Strong match", tier="APPLY")
    check(f"APPLY untouched: {desc[:55] or '(no description)'}", out["tier"] == "APPLY", out["reason"])
out = run(gusto, "strong C++ + Unreal, no game projects", tier="APPLY_CAVEAT")
check("a caveat that is not about graduation is untouched",
      out == {"tier": "APPLY_CAVEAT", "reason": "strong C++ + Unreal, no game projects"})

print("\n-- INELIGIBLE direction --")
out = run(gusto, "Expected graduation May 2028–December 2028; you graduate December 2027.")
check("INELIGIBLE, May 2028 fits -> APPLY_CAVEAT naming May 2028",
      out["tier"] == "APPLY_CAVEAT" and "includes May 2028" in out["reason"], out["reason"])
out = run("Expected graduation date between December 2026 and June 2027.",
          "Requires graduation December 2026–June 2027; you graduate December 2027.")
check("INELIGIBLE, neither date fits, 6-month miss -> near miss",
      out["tier"] == "APPLY_CAVEAT" and out["reason"].endswith("(near miss)"), out["reason"])
out = run("Open to students graduating in 2029.", "Requires graduation in 2029; you graduate December 2027.")
check("INELIGIBLE, 13-month miss stands", out["tier"] == "INELIGIBLE", out["reason"])
out = run("Class of 2028 only.", "Class of 2028 students only; you graduate December 2027.")
check("a 'Class of 2028' rejection is a year May 2028 meets (third review)",
      out["tier"] == "APPLY_CAVEAT" and "includes May 2028" in out["reason"], out["reason"])
out = run("Class of 2030 only.", "Class of 2030 students only; you graduate December 2027.")
check("a 'Class of 2030' rejection stands (more than six months)", out["tier"] == "INELIGIBLE", out["reason"])
out = run(gusto, "Requires an MS; expected graduation May 2028 or later.")
check("a rejection naming another hard block stands", out["tier"] == "INELIGIBLE", out["reason"])
out = run(gusto, "Expected graduation May 2028 or later.", hard_ineligible=True)
check("a deterministic rejection stands", out["tier"] == "INELIGIBLE")
out = run("Freshmen only, graduating 2029 - 2030.", "Freshmen only (graduating 2029-2030).")
check("first-year programs stand", out["tier"] == "INELIGIBLE")


print("\n-- shapes the 60-day replay found (real posting wording) --")
seen = [
    # Strava (4 postings) and Kendra Scott: a list that includes December 2027.
    ("with an expected graduation date of May 2027, December 2027, or May 2028 — OR – have recently "
     "completed or are currently enrolled in a coding bootcamp", [G.Window((2027, 5), (2027, 5)), G.Window((2027, 12), (2027, 12)), G.Window((2028, 5), (2028, 5))]),
    # Enterprise Mobility: "either ... or ..." then an OR clause about a bootcamp date.
    ("a graduation date of either December 2027 or May 2028 OR must have successfully completed a "
     "certification from a formal technical bootcamp prior to May 2027", [G.Window((2027, 12), (2027, 12)), G.Window((2028, 5), (2028, 5))]),
    # Raft: an allowance for people who already graduated, not a requirement.
    ("Must be currently enrolled in an accredited undergraduate program; candidates who graduated in "
     "May 2026 will also be considered", []),
    # Process Development / Vertex: a condition, not a window.
    ("You must be enrolled in an advanced degree program if graduating before June 2027", []),
    # Eulerity, Illumio, Formulary: each listed alternative is its own window (final review, 2026-12-18: a
    # list names those dates, not the gap between them).
    ("Graduating December 2026 or May 2027 from a Bachelor's degree program",
     [G.Window((2026, 12), (2026, 12)), G.Window((2027, 5), (2027, 5))]),
    ("an expected graduation date in Winter 2026/Spring 2027", [G.Window((2026, 12), (2026, 12)), G.Window((2027, 5), (2027, 5))]),
    ("graduating in 2028 or 2029", [G.Window((2028, 1), (2028, 12)), G.Window((2029, 1), (2029, 12))]),
    # John Deere: "Spring of 2028".
    ("Graduation date of Spring of 2028 or later", [G.Window((2028, 5), None)]),
]
for text, want in seen:
    got = G.description_windows(text)
    check(f"replay shape: {text[:60]}", got == want, f"got {got}")
# Smartsheet: a year that misses by a month next to a standing he holds.
for text in ["Currently pursuing a Bachelor's degree in Computer Science, and will graduate in 2028 (rising senior) "
             "or 2029 (rising junior).",
             "Be a rising senior (will graduate in 2028) or a rising junior (will graduate in 2029)."]:
    out = run(text, "Strong match", tier="APPLY")
    check(f"year + 'rising senior' leaves APPLY: {text[-45:]}", out["tier"] == "APPLY", out["reason"])
out = run("Must be planning on graduating in 2028. This should be your final internship before graduating.",
          "Strong match", tier="APPLY")
check("a year May 2028 falls in (Palantir, 2028) stays APPLY", out["tier"] == "APPLY", out["reason"])
out = run("Must be planning on graduating in 2029.", "Strong match", tier="APPLY")
check("a year neither date falls in (2029) becomes APPLY_CAVEAT", out["tier"] == "APPLY_CAVEAT", out["reason"])
for text in [seen[0][0], seen[1][0], seen[2][0], seen[3][0]]:
    out = run(text, "Strong match", tier="APPLY")
    check(f"APPLY untouched: {text[:50]}", out["tier"] == "APPLY", out["reason"])


print("\n-- graduation timeline policy (December 2027 default, May 2028 alternative) --")
POLICY = [
    # (posting text, the window a model reason would cite, expected timeline,
    #  expected APPLY result, expected INELIGIBLE result)
    ("Currently pursuing a degree in Computer Science.", "December 2027 or later", None, "APPLY", "review"),
    ("Expected graduation December 2027 or later.", "December 2027 or later", "default", "APPLY", "flip"),
    ("Students graduating in 2027 or 2028.", "January 2027 to December 2028", "default", "APPLY", "flip"),
    ("Expected graduation May 2028 or later.", "May 2028 or later", "alternative", "APPLY", "alt"),
    ("Students graduating between January and December 2028.", "between January 2028 and December 2028",
     "alternative", "APPLY", "alt"),
    ("Students graduating in 2029.", "2029 or later", "neither", "miss", "stand"),
    ("Expected graduation June 2028 or later.", "June 2028 or later", "neither", "miss", "near"),
    ("Must graduate no later than May 2027.", "by May 2027", "neither", "miss", "stand"),
]
for text, cite, tl, want_apply, want_inel in POLICY:
    got_tl = G.timeline(G.description_windows(text))
    check(f"timeline: {text} -> {tl}", got_tl == tl, str(got_tl))
    out = run(text, "Strong match", tier="APPLY")
    got = ("APPLY" if out["tier"] == "APPLY"
           else "miss" if out["reason"].startswith("Graduation window") else out["reason"])
    check(f"APPLY with '{text}' -> {want_apply}", got == want_apply, out["reason"])
    out = run(text, f"Requires graduation {cite}; you graduate December 2027.")
    got = ("stand" if out["tier"] == "INELIGIBLE"
           else "near" if out["reason"].endswith("(near miss)")
           else "alt" if "includes May 2028" in out["reason"]
           else "flip" if out["reason"].startswith("Overridden") else "review")
    check(f"INELIGIBLE with '{text}' -> {want_inel}", got == want_inel, out["reason"])
check("a near-miss reason never names May 2028",
      "2028" not in run("Expected graduation date between December 2026 and June 2027.",
                        "Requires graduation December 2026–June 2027; you graduate December 2027.")["reason"].split("(near")[0]
      .replace("12/2026", "").replace("06/2027", ""))
check("the default graduation date is unchanged", G.CANDIDATE_GRAD == (2027, 12))
check("shared-year range: 'May–August 2028'", G.parse_window("graduating May–August 2028") == G.Window((2028, 5), (2028, 8)))


print("\n-- independent review, 2026-12-18: regressions --")
# B5: contractions and explicit exclusions
check("'won't graduate before' is a floor", G.parse_window("You won't graduate before May 2028.") == G.Window((2028, 5), None))
check("'shouldn't be graduating before' is a floor",
      G.parse_window("You shouldn't be graduating before May 2028.") == G.Window((2028, 5), None))
for text, tl in [("Students graduating in December 2027 are not eligible.", "alternative"),
                 ("This role is not open to students graduating in 2027.", "alternative"),
                 ("Students graduating in December 2027 or May 2028 are not eligible.", "neither"),
                 ("Students graduating in May 2027 are not eligible.", "default"),
                 ("Eligibility: (not graduating in December 2027)", "alternative")]:
    tl_got = G.timeline(G.description_windows(text), G.excluded_windows(text))
    check(f"exclusion: {text} -> {tl}", tl_got == tl, str(tl_got))
out = run("Students graduating in December 2027 or May 2028 are not eligible.", "Strong match", tier="APPLY")
check("APPLY + an exclusion covering both dates -> APPLY_CAVEAT", out["tier"] == "APPLY_CAVEAT", out["reason"])
out = run("Students graduating in December 2027 are not eligible.", "Strong match", tier="APPLY")
check("APPLY + an exclusion of December 2027 only stays APPLY (May 2028 fits)", out["tier"] == "APPLY", out["reason"])
# M2: sentences that are not requirements never downgrade
for text in ["We also welcome candidates who graduated before December 2026.",
             "New graduates (graduating between December 2026 and June 2027) should apply to our New Grad program.",
             "Graduates of 2026 may apply to our analyst program.",
             "Graduation in May 2027 preferred.",
             "Expected graduation: December - May 2028."]:
    out = run(text, "Strong match", tier="APPLY")
    check(f"APPLY untouched: {text[:60]}", out["tier"] == "APPLY", out["reason"])
check("a 'Preferred Qualifications' heading after the requirement is not a preference",
      G.description_windows("Must have an anticipated graduation date in May 2027 Must be authorized to work in the US "
                            "Preferred Qualifications Python") == [G.Window((2027, 5), (2027, 5))])
check("an exclusion cue two bullets away does not turn a requirement into an exclusion",
      G.excluded_windows("Program Duration: June 2027 - August 2027 Required Qualifications Graduating between December "
                         "2027 and June 2028 Strong communication skills Applicants who need sponsorship will not be "
                         "considered") == [])
check("cross-year range 'December - May 2028'",
      G.description_windows("Expected graduation: December - May 2028.") == [G.Window((2027, 12), (2028, 5))])
check("'after May 2028' starts in June", G.parse_window("graduating after May 2028") == G.Window((2028, 6), None))
# B6: graduation rejections whose reason has no qualifier are still checked
for desc, reason, want in [
        ("Expected graduation: Spring 2028.", "Expected graduation Spring 2028; you graduate December 2027.", "alt"),
        ("Must graduate May 2028.", "Must graduate May 2028", "alt"),
        ("Students graduating in 2028.", "Requires graduation in 2028", "alt"),
        ("Expected graduation Spring 2028.", "Requires Spring 2028 graduation", "alt"),
        ("Expected graduation June 2028.", "Expected graduation June 2028", "near")]:
    out = run(desc, reason)
    got = ("stand" if out["tier"] == "INELIGIBLE" else "near" if out["reason"].endswith("(near miss)")
           else "alt" if "includes May 2028" in out["reason"] else out["reason"])
    check(f"INELIGIBLE '{reason}' -> {want}", got == want, out["reason"])
# M6: a graduation-only caveat the posting's window resolves becomes APPLY
for desc, reason, want in [
        ("Expected graduation date of May 2028 or later.", "asks Spring 2028 grads; you finish Dec 2027", "APPLY"),
        ("Must graduate in 2028.", "asks 2028 grads; you finish Dec 2027", "APPLY"),
        ("Expected graduation date of June 2028 or later.", "asks June 2028 grads; you finish Dec 2027", "APPLY_CAVEAT"),
        ("Expected graduation date of May 2028 or later.", "Overridden: posting's graduation window (05/2028 or later) "
         "includes May 2028, your semester-off date; verify other requirements", "APPLY_CAVEAT"),
        ("Expected graduation date of May 2028 or later.", "Graduation window 05/2028 or later misses Dec 2027", "APPLY_CAVEAT"),
        ("Expected graduation date of May 2028 or later.", "asks 2028 grads and a Master's degree", "APPLY_CAVEAT"),
        ("Open to the Class of 2028.", "Class of 2028 only; you finish Dec 2027", "APPLY_CAVEAT"),
        ("Graduating May 2028 or later. Graduation date on or after December 2026.", "asks 2028 grads", "APPLY_CAVEAT"),
        # review, 2026-12-18: a caveat that also names another concern is not lifted
        ("Enrolled in an MBA program with an expected graduation date of December 2027 or Spring 2028.",
         "Requires MBA enrollment; candidate is undergraduate (BS, graduating Dec 2027)", "APPLY_CAVEAT"),
        ("Have a graduation date between September 2027 to August 2028.",
         "Product/Agile focus, no software engineering; graduation Sept 2027-Aug 2028", "APPLY_CAVEAT"),
        ("Must reside in the Chicagoland area. Graduating in 2028 or 2029.",
         "Hybrid onsite in Rosemont, IL; expects 2028-2029 grads (you finish Dec 2027)", "APPLY_CAVEAT"),
        ("Candidates must be graduating in Spring 2028 or later.",
         "prefers 3.5 GPA; asks Spring 2028 grads, you finish Dec 2027", "APPLY_CAVEAT"),
        ("Graduating December 2027 or later.", "asks December 2027 or later; you graduate December 2027", "APPLY"),
        # second review: anything besides the date keeps the caveat
        ("Expected graduation May 2028 or later.", "asks Spring 2028 grads (requires US citizenship and an active clearance)", "APPLY_CAVEAT"),
        ("Expected graduation May 2028 or later.", "asks 2028 grads (on-site 5 days in NYC, unpaid)", "APPLY_CAVEAT"),
        ("Expected graduation May 2028 or later.", "asks 2028 grads, rising juniors only; you finish Dec 2027", "APPLY_CAVEAT"),
        ("Expected graduation May 2028 or later.", "2028 graduation, Rust required; you finish Dec 2027", "APPLY_CAVEAT"),
        ("Expected graduation May 2028 or later.", "expects 2028 graduates in a 5-year co-op program", "APPLY_CAVEAT")]:
    out = run(desc, reason, tier="APPLY_CAVEAT")
    check(f"caveat '{reason[:45]}' -> {want}", out["tier"] == want, out["reason"])


print("\n-- second independent review, 2026-12-18: regressions --")
for text, tl in [
        ("Must graduate in 2029 Non-US candidates are not eligible", "neither"),
        ("Class of 2029 Candidates requiring sponsorship will not be considered", "neither"),
        ("Rising seniors are not eligible; candidates must graduate in 2029.", "neither"),
        ("Students graduating before May 2028 are not eligible.", "alternative"),
        ("Applicants must not be planning to graduate before June 2028.", "neither"),
        ("Candidates who are not set to graduate prior to June 2028.", "neither"),
        ("Must graduate before December 2027.", "neither")]:
    got = G.timeline(G.description_windows(text), G.excluded_windows(text))
    check(f"review2: {text} -> {tl}", got == tl, str(got))
check("a negated class standing does not count", not G.names_candidate_stage(
    "Not open to rising seniors; students must be graduating in 2029."))
check("a positive class standing counts", G.names_candidate_stage("will graduate in 2028 (rising senior) or 2029"))
for text in ["Our New Grad program is for students graduating between December 2026 and June 2027.",
             "For students graduating in May 2027, we offer a separate Associate program.",
             "Return offers are extended to interns graduating in May 2027.",
             "Upon graduation in 2029, interns may receive a full-time offer.",
             "Interns graduating by June 2027 may be considered for full-time conversion.",
             "Graduating in December 2026? Check out our New Grad role."]:
    out = run(text, "Strong match", tier="APPLY")
    check(f"other-program sentence leaves APPLY: {text[:50]}", out["tier"] == "APPLY", out["reason"])
out = run("Students graduating before May 2028 are not eligible.", "Requires graduation May 2028 or later; you graduate December 2027.")
check("an exclusion that May 2028 escapes rescues the rejection", out["tier"] == "APPLY_CAVEAT", out["reason"])
out = run("Must graduate before December 2027.", "asks grads before Dec 2027; you finish Dec 2027", tier="APPLY_CAVEAT")
check("a caveat whose window neither date meets is not lifted, and says so",
      out["tier"] == "APPLY_CAVEAT" and out["reason"].startswith("Graduation window"), out["reason"])
for text, want in [("Expected graduation May 2028 or later.", "alternative"), ("Students graduating in 2029.", "default"),
                   ("Graduating December 2027 or later.", "default"), ("No requirement here.", "default"),
                   ("Students graduating in December 2027 are not eligible.", "alternative")]:
    check(f"resume_timeline: {text} -> {want}", G.resume_timeline(text) == want, G.resume_timeline(text))


print("\n-- third independent review, 2026-12-18: regressions --")
for text, want in [
        ("Preferred Qualifications: Computer Science major with an expected graduation date of Spring 2028.", "default"),
        ("Required Qualifications: expected graduation date of Spring 2028. Preferred Qualifications: Python.", "alternative"),
        ("Bachelor's students graduating in 2028. Students graduating in December 2027 are also eligible.", "default"),
        ("Students graduating in December 2027 aren't eligible.", "alternative"),
        ("Students graduating in December 2027 must not apply.", "alternative"),
        ("Students graduating in 2027 are not eligible for full-time conversion.", "default"),
        ("Graduating no earlier than May 2028 and no later than December 2028.", "alternative"),
        ("Graduating in 2029 and can intern from January 2028 through May 2028.", "default"),
        ("Graduation date of 06/2028 or later.", "default"),
        ("Must not graduate until May 2028.", "alternative"),
        ("Graduating no sooner than May 2028.", "alternative")]:
    check(f"resume_timeline: {text[:70]} -> {want}", G.resume_timeline(text) == want, G.resume_timeline(text))
for text, tl in [("Graduating no earlier than June 2028 and no later than June 2029.", "neither"),
                 ("Graduating in 2029 and can intern from January 2028 through May 2028.", "neither"),
                 ("Graduation date of 06/2028 or later.", "neither"),
                 ("Expected graduation in May 2029. Students graduating in December 2027 are also eligible.", "default")]:
    got = G.timeline(*G._classified_windows(text))
    check(f"timeline: {text[:60]} -> {tl}", got == tl, str(got))
out = run("Graduation date between December 2028 and May 2029 (Class of 2029).", "OCaml-heavy stack; no OCaml experience",
          tier="APPLY_CAVEAT")
check("a caveat on a posting with two windows that shut out both dates says so first",
      out["reason"].startswith("Graduation window"), out["reason"])
out = run("Graduation date between December 2028 and May 2029 (Class of 2029).", "Strong match", tier="APPLY")
check("an APPLY on a posting with two windows that shut out both dates becomes a caveat",
      out["tier"] == "APPLY_CAVEAT", out["reason"])
out = run("Expected graduation in May 2029. Students graduating in December 2027 are also eligible.",
          "Requires graduation May 2029; you graduate December 2027.")
check("an 'also eligible' December 2027 rescues the rejection", out["tier"] == "APPLY_CAVEAT", out["reason"])
out = C._never_skip_github_sourced({"id": "gh:x"}, {"tier": "INELIGIBLE", "reason": "Quant/HFT firm; profile rules out this sector."})
check("a tracker row the model rejected is marked as a rule's rewrite",
      out["tier"] == "APPLY_CAVEAT" and out["reason"].startswith("Review: tracker listing the model rejected"), out["reason"])
import gold_star
check("...and never starred", not gold_star.is_starred({"company": "Jane Street", "title": "Software Engineer Intern",
                                                         "is_easy_apply": False, **out}))

print("\n-- the parser never makes a rejection --")
corpus = [d for _, d, _, _ in REAL] + [t for t, _ in mixed + neg + years] + [gusto, "", "Class of 2029"]
made = [d[:50] for d in corpus for tier in ("APPLY", "APPLY_CAVEAT")
        if run(d, "x", tier=tier)["tier"] == "INELIGIBLE"]
check("no APPLY or APPLY_CAVEAT becomes INELIGIBLE", not made, str(made))

print("\n-- end to end: classify() with a stubbed model, then the star rule --")
import gold_star


class _Block:
    type = "tool_use"

    def __init__(self, data):
        self.input = data


class _Resp:
    def __init__(self, data):
        self.content = [_Block(data)]


class _Msgs:
    def __init__(self, data):
        self.data = data

    def create(self, **kw):
        return _Resp(dict(self.data))


class _Client:
    def __init__(self, data):
        self.messages = _Msgs(data)


_saved = (C._client, C.MODEL)
try:
    C.MODEL = "test-model"
    C._client = _Client({"tier": "APPLY", "reason": "Ruby, React, Python", "suggested_resume": "General", "salary": ""})
    C._profile = "test profile"
    job = {"id": "e2e", "title": "Software Engineer Intern", "company": "Gusto", "location": "New York, NY",
           "description": gusto + " " + "We build payroll software. " * 20}
    res = C.classify(job)
    check("classify(): model APPLY on a window May 2028 meets stays APPLY", res["tier"] == "APPLY", str(res))
    C._client = _Client({"tier": "APPLY", "reason": "Ruby, React, Python", "suggested_resume": "General", "salary": ""})
    job_n = dict(job, description="Expected graduation date between June 2028 and December 2028. "
                                  + "We build payroll software. " * 20)
    res_n = C.classify(job_n)
    check("classify(): model APPLY on a window neither date meets ends APPLY_CAVEAT", res_n["tier"] == "APPLY_CAVEAT", str(res_n))
    check("and is not starred", not gold_star.is_starred({**job_n, **res_n}))
    C._client = _Client({"tier": "APPLY", "reason": "Ruby, React, Python", "suggested_resume": "General", "salary": ""})
    job2 = dict(job, description="Undergraduate students must be available from May 2027 to August 2027. "
                                 + "We build payroll software. " * 20)
    res2 = C.classify(job2)
    check("classify(): availability dates leave APPLY alone", res2["tier"] == "APPLY", str(res2))
finally:
    C._client, C.MODEL = _saved
    C._profile = None

print("\n-- final automation review, 2026-12-18: decision states and regressions --")
DECISION_CASES = [
    # (description, graduation_status, printed timeline)
    ("Minimum Qualifications\nPursuing a BS in CS\nPreferred Qualifications\n\u2022 Experience with Python\n"
     "\u2022 Graduating in May 2028", "no_requirement", "default"),
    ("Preferred Qualifications:\n\u2022 Python\n\u2022 Some SQL\n\nAbout the role, more text here.\n"
     "Minimum Qualifications:\n\u2022 Graduating in May 2028", "alternative_only", "alternative"),
    ("Expected graduation May 2028 or later. December 2027 graduates are also eligible.", "default_fits", "default"),
    ("Must graduate in 2028, and applicants without work authorization are not eligible.", "alternative_only",
     "alternative"),
    ("Students graduating in December 2027 are not eligible. Must graduate in 2028.", "alternative_only", "alternative"),
    ("Must graduate in May 2027 or May 2028.", "alternative_only", "alternative"),
    ("Expected graduation date must be a minimum of May 2028.", "alternative_only", "alternative"),
    ("Expected graduation date must be a maximum of May 2027.", "neither", "default"),
    ("Candidates must be graduating in 2029.", "neither", "default"),
    ("Currently pursuing a Bachelor's degree with expected graduation in Spring/Summer 2027.", "neither", "default"),
    ("Graduation date: around the 2028 timeframe roughly", "no_evidence", "default"),
    ("Please list your expected graduation date on your resume.", "no_requirement", "default"),
    ("We build payroll software.", "no_requirement", "default"),
    ("", "no_requirement", "default"),
    ("Graduating December 2027 or later.", "default_fits", "default"),
    # Santander (three-day preview, 2026-12-19): two months sharing one year
    ("Undergraduate students with an anticipated graduation date of May/ June 2028.", "alternative_only", "alternative"),
    ("Expected graduation date of May or June 2027.", "neither", "default"),
    ("Expected graduation date of November/December 2027.", "default_fits", "default"),
    # independent verification, 2026-12-19: separate required sentences must all be met, and an unreadable mandatory
    # date leaves the whole requirement unresolved
    ("Must graduate in 2028. Must graduate before May 2027.", "neither", "default"),
    ("Must graduate in 2028. Graduation date: around the 2029 timeframe.", "no_evidence", "default"),
    ("Graduating December 2027 or May 2028. Must graduate by May 2028.", "default_fits", "default"),
    ("Graduation date on or after December 2026. Graduation date of May 2028 or later.", "alternative_only",
     "alternative"),
]
for text, status, tl in DECISION_CASES:
    d = G.graduation_decision(text)
    check(f"decision: {text[:60]!r} -> {status}/{tl}",
          d["graduation_status"] == status and d["graduation_timeline"] == tl and d["graduation_status"] in G.DECISIONS,
          str(d))
    check(f"resume_timeline agrees: {text[:40]!r}", G.resume_timeline(text) == tl)
# "neither" and "no_evidence" never print May 2028 and are never reported as a fit
for text, status, _ in DECISION_CASES:
    if status in ("neither", "no_evidence"):
        check(f"held, not a fit: {text[:40]!r}", G.graduation_decision(text)["graduation_timeline"] == "default")

print(f"\n{_pass} passed, {_fail} failed")
sys.exit(1 if _fail else 0)
