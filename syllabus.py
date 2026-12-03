"""The classes and core papers teachers can choose from.

BCA: Bengaluru City University, "Syllabus for BCA [General], 2026-27 onwards" (CBCS, as per SEP),
course structure for semesters I-VI. Course codes are the university's.

BCA (AI & ML): papers as set by the department. Semesters I and II share the BCA papers; III and IV
have their own. The university codes for this programme aren't listed here yet, so these papers
have no code (add them in _AIML below when you have them).

Only theory papers are listed. Labs (codes ending in P), languages (L1/L2), Constitutional Values,
Environmental Studies, the project (PJ) and the internship (IS) are left out on purpose. Of the
skill-enhancement papers, Probability and Statistics (IV) and Quantitative Techniques (V) are
included because they are taught and assessed like the other papers. Update this file when the
syllabus changes.
"""
from __future__ import annotations

import re

SOURCE = "Bengaluru City University, BCA under SEP (2026-27 onwards), and BCA (AI & ML): theory papers"

Paper = tuple[str, str]  # (course code or "", title exactly as in the syllabus)

_BCA: dict[str, list[Paper]] = {
    "I": [("24BCA11", "Discrete Structure"),
          ("24BCA12", "Problem Solving Technique"),
          ("24BCA13", "Computer Architecture")],
    "II": [("24BCA21", "Data Structures"),
           ("24BCA22", "Object Oriented Programming Using Java"),
           ("24BCA23", "Operating System")],
    "III": [("24BCA31", "Database Management System"),
            ("24BCA32", "Python Programming"),
            ("24BCA33", "Computer Networks"),
            ("24BCA34", "Cyber Security")],
    "IV": [("24BCA41", "Artificial Intelligence"),
           ("24BCA42", "Design and Analysis of Algorithms"),
           ("24BCA43", "Internet Technologies"),
           ("24BCA44", "Ethical Hacking"),
           ("24BCASE1", "Probability and Statistics")],
    "V": [("24BCA51", "Web Programming"),
          ("24BCA52", "Data Analytics"),
          ("24BCA53", "Software Engineering"),
          ("24BCA54", "Cryptography and Network Security"),
          ("24BCASE2", "Quantitative Techniques")],
    "VI": [("24BCA61", "Machine Learning"),
           ("24BCA62", "Cloud Computing"),
           ("24BCA63", "Data Mining"),
           ("24BCA64", "Theory of Computation")],
}

_AIML: dict[str, list[Paper]] = {
    "I": [("", title) for _, title in _BCA["I"]],    # same papers as I Semester BCA
    "II": [("", title) for _, title in _BCA["II"]],  # same papers as II Semester BCA
    "III": [("", "Database Management System"),
            ("", "Python Programming"),
            ("", "Design and Analysis of Algorithms"),
            ("", "Feature Engineering")],
    "IV": [("", "Artificial Intelligence"),
           ("", "Data Analytics"),
           ("", "Internet of Things"),
           ("", "Data Visualization"),
           ("", "Probability and Statistics")],
}

# programme suffix (as it appears in the class name) -> semester -> papers
PROGRAMMES: list[tuple[str, str, dict[str, list[Paper]]]] = [
    ("BCA", "BCA", _BCA),
    ("BCA (AI & ML)", "BCA (AI & ML)", _AIML),
]

_ORDER = ["I", "II", "III", "IV", "V", "VI"]


def class_name(semester: str, programme: str = "BCA") -> str:
    return f"{semester} Semester {programme}"


# class name -> papers, and the order teachers see them in: per programme, odd semesters then even
CLASSES: dict[str, list[Paper]] = {}
GROUPS: list[tuple[str, list[str]]] = []
for _label, _programme, _papers in PROGRAMMES:
    for _parity, _sems in (("odd semesters", [s for s in _ORDER[0::2] if s in _papers]),
                           ("even semesters", [s for s in _ORDER[1::2] if s in _papers])):
        GROUPS.append((f"{_label} · {_parity}", [class_name(s, _programme) for s in _sems]))
        for s in _sems:
            CLASSES[class_name(s, _programme)] = _papers[s]

CLASS_NAMES = [n for _, names in GROUPS for n in names]

# 'III Semester BCA (AI & ML), Section A (demo)' -> 'III Semester BCA (AI & ML)'; the optional
# programme part is tried first, so 'I Semester BCA (AI & ML)' never reads as 'I Semester BCA'
_CLASS_RE = re.compile(r"^((I|II|III|IV|V|VI) Semester BCA(?: \(AI & ML\))?)(?=$|[ ,])")


def syllabus_class(name: str | None) -> str | None:
    """The syllabus class a class belongs to, or None for older classes not tied to one."""
    m = _CLASS_RE.match(name or "")
    return m.group(1) if m and m.group(1) in CLASSES else None


def semester_of(name: str | None) -> str | None:
    """'III Semester BCA (AI & ML)' -> 'III'."""
    found = syllabus_class(name)
    return found.split(" ", 1)[0] if found else None


def papers_for(name: str | None) -> list[dict] | None:
    """The core papers of a class, or None for older classes not tied to the syllabus."""
    found = syllabus_class(name)
    if not found:
        return None
    return [{"code": code, "title": title} for code, title in CLASSES[found]]


def as_json() -> dict:
    return {
        "source": SOURCE,
        "groups": [{"label": label, "classes": names} for label, names in GROUPS],
        "papers": {n: papers_for(n) for n in CLASS_NAMES},
    }
