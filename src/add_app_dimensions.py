"""Add group work, lecture recording and background-needed data to the v2 app.

The v2 HTML embeds its course data as JSON in <script id="preview-data">. This script
rolls the review-level LLM labels (cleaned/review_labels.csv) up to course level and
writes three fields into that JSON, leaving every other field untouched:

  assessment.group_work  yes / no / unknown
      required -> yes; none or optional -> no (group work is not required).
  assessment.recording   yes / no / unknown
      yes or partial -> yes (at least some lectures are recorded); no -> no.
  background_needed      true / false
      Mean of beginner_friendly=0, background_helpful=0.5, background_dependent=1 over
      the reviews that mention background, flagged when the mean is >= 0.6 and at least
      two reviews mention it.

For group work and recording, the course value is the majority of the reviews that mention
it. A tie, or no review mentioning it, gives unknown. Running the script again overwrites
the same fields, so it is safe to re-run.

Usage: python src/add_app_dimensions.py release/v2/UST-Course-Vibe-Match-v2.html
"""
import json
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
BACKGROUND_SCORE = {"beginner_friendly": 0.0, "background_helpful": 0.5, "background_dependent": 1.0}
BACKGROUND_THRESHOLD = 0.6
BACKGROUND_MIN_REVIEWS = 2
YES_NO = {
    "group_work": {"required": "yes", "none": "no", "optional": "no"},
    "recording": {"yes": "yes", "partial": "yes", "no": "no"},
}
LABELS = {"group_work": "Group work", "recording": "Lecture recording"}


def majority(values):
    yes, no = (values == "yes").sum(), (values == "no").sum()
    if yes == no:
        return "unknown"
    return "yes" if yes > no else "no"


def course_values():
    labels = pd.read_csv(ROOT / "cleaned/review_labels.csv")
    courses = pd.read_csv(ROOT / "cleaned/reviews_clean.csv", usecols=["hash", "course"])
    df = labels.merge(courses, on="hash", validate="one_to_one")
    out = {}
    for course, g in df.groupby("course"):
        rec = {}
        for dim, mapping in YES_NO.items():
            rec[dim] = majority(g[dim].map(mapping).dropna())
        bg = g["background"].map(BACKGROUND_SCORE).dropna()
        rec["background_needed"] = bool(len(bg) >= BACKGROUND_MIN_REVIEWS and bg.mean() >= BACKGROUND_THRESHOLD)
        out[course] = rec
    return out


def main(path):
    path = Path(path)
    html = path.read_text(encoding="utf-8")
    pat = re.compile(r'(<script id="preview-data" type="application/json">)(.*?)(</script>)', re.S)
    m = pat.search(html)
    if not m:
        sys.exit("preview-data block not found")
    data = json.loads(m.group(2))

    for dim, label in LABELS.items():
        if dim not in data["assessments"]:
            data["assessments"].append(dim)
        data["assessment_labels"][dim] = label

    values = course_values()
    matched = 0
    for c in data["courses"]:
        v = values.get(c["code"])
        matched += v is not None
        for dim in YES_NO:
            c["assessment"][dim] = v[dim] if v else "unknown"
        c["background_needed"] = bool(v and v["background_needed"])

    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    path.write_text(html[: m.start(2)] + blob + html[m.end(2):], encoding="utf-8")

    n = len(data["courses"])
    print(f"{matched} of {n} app courses have review labels")
    for dim in YES_NO:
        counts = pd.Series([c["assessment"][dim] for c in data["courses"]]).value_counts().to_dict()
        print(f"{dim}: {counts}")
    flagged = sorted(c["code"] for c in data["courses"] if c["background_needed"])
    print(f"background_needed: {len(flagged)} courses: {', '.join(flagged)}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ROOT / "release/v2/UST-Course-Vibe-Match-v2.html")
