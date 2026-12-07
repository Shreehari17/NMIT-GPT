"""Read-only faculty identity resolution for timetable previews."""

import re
from collections import defaultdict


HONORIFICS = re.compile(
    r"\b(?:dr|prof|mr|mrs|ms)\.?\s+",
    flags=re.IGNORECASE,
)


def normalize_name(value):
    text = HONORIFICS.sub("", str(value or "").strip())
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def resolve_faculty(value, faculty_rows):
    """Return a unique match, ambiguous candidates, or unresolved."""

    raw = str(value or "").strip()

    if not raw:
        return {"status": "missing", "faculty_id": None}

    if raw.casefold() == "all faculty":
        return {"status": "all_faculty", "faculty_id": None}

    shortform = raw.upper()

    shortform_matches = [
        row for row in faculty_rows
        if str(row.get("faculty_shortform") or "").strip().upper()
        == shortform
    ]

    if shortform_matches:
        matches = shortform_matches
        match_type = "shortform"
    else:
        normalized = normalize_name(raw)
        matches = [
            row for row in faculty_rows
            if normalize_name(row.get("name")) == normalized
        ]
        match_type = "name"

    if len(matches) == 1:
        row = matches[0]
        return {
            "status": "matched",
            "faculty_id": row["faculty_id"],
            "name": row.get("name"),
            "match_type": match_type,
        }

    if len(matches) > 1:
        return {
            "status": "ambiguous",
            "faculty_id": None,
            "candidates": [
                {"faculty_id": row["faculty_id"], "name": row.get("name")}
                for row in matches
            ],
        }

    return {
        "status": "unresolved",
        "faculty_id": None,
    }


def parse_batch_faculty(text):
    """Parse D1:MBG+YMB / D2:RD+BPV and equivalent hyphen format."""

    raw = str(text or "").strip()

    if not raw:
        return []

    results = []

    for part in re.split(r"[/|]", raw):
        part = part.strip()
        match = re.fullmatch(
            r"([A-Za-z]+\d+)\s*[:-]\s*(.+)",
            part,
        )

        if not match:
            return []

        batch = match.group(1).upper()

        for faculty in match.group(2).split("+"):
            faculty = faculty.strip()
            if not faculty:
                return []
            results.append({
                "batch": batch,
                "faculty": faculty,
            })

    return results
