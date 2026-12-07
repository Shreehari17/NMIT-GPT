"""V4: full-page timetable reading, no unverified AI-generated crop coordinates.

The first vision call reads the printed time header, then six independent day
calls receive the SAME full page plus a fixed list of allowable slots.  This
is deliberately fail-closed on obvious hallucinations and does not write data.
"""
from __future__ import annotations
import re
from typing import Any

from backend.routes.timetable_grid_extraction import DAYS, render_pages, provider_json
from backend.routes.timetable_validation import time_slot

HEADER_PROMPT = """You are transcribing a weekly college timetable image. Look at ONLY the
WEEKLY TIMETABLE GRID at the top, not the subject legend or IMPORTANT DATES box.
Copy the column headers in exact left-to-right order, including BREAK and LUNCH
columns. DO NOT make up time intervals. Interpret afternoon 1:30 as 13:30.
Identify the class/section printed above the grid. Return ONLY JSON:
{"class_label":"VII(A)","time_slots":["09:00-09:55","09:55-10:05"],"warnings":[]}
Those values are an OUTPUT FORMAT EXAMPLE, NOT a timetable to copy. Read the image.
If header is unreadable return time_slots:[]; do not guess.
"""


DAY_PROMPT = """You are extracting a college timetable from a full-page image.

TASK:
Read ONLY the {day} row in the weekly timetable grid.

The time columns have already been extracted and validated.
They appear in exact LEFT-TO-RIGHT order:

{slots}

The verified section ID is: {section}

Use exactly this section ID for EVERY extracted row.
Never assume or hardcode any semester, class, or section.

IMPORTANT DOCUMENT STRUCTURE:
The document may contain:
- A weekly timetable grid
- A subject-code legend
- Important dates or announcements
- Faculty details or room information

Extract schedule entries ONLY from the timetable grid.

Use the subject legend ONLY to expand subject codes that are
actually printed inside the timetable grid.

Never extract timetable entries from unrelated document sections.

------------------------------------------------------------
1. VISUAL COLUMN ALIGNMENT
------------------------------------------------------------

Read the requested weekday visually from LEFT TO RIGHT.

Each supplied time slot corresponds to one timetable column.

For every column:
- Identify its actual horizontal boundaries.
- Identify the cell occupying that column in the requested day.
- Read the subject code or activity inside that cell.
- Never shift an activity to an adjacent column.
- Never infer an activity from neighboring weekdays.
- Do not fill blank timetable cells with invented entries.

The physical grid boundaries take priority over OCR reading order.

------------------------------------------------------------
2. HORIZONTALLY MERGED CELLS
------------------------------------------------------------

Some timetable activities span multiple consecutive periods.

For every horizontally merged cell:
- Identify its visible left and right boundaries.
- Determine exactly which time columns it occupies.
- Emit ONE row for EACH occupied time slot.
- Repeat the same activity across those occupied periods.
- Never extend an activity beyond its actual cell boundary.

Do not assume that laboratories, training sessions,
electives, or projects occupy any fixed number of periods.

Determine their duration ONLY from the visible grid.

------------------------------------------------------------
3. VERTICALLY MERGED BREAK AND LUNCH CELLS
------------------------------------------------------------

BREAK and LUNCH may be displayed in vertically merged cells
shared across several weekdays.

For the requested {day}:
- Check whether the BREAK column intersects that day's row.
- Check whether the LUNCH column intersects that day's row.
- If a shared BREAK or LUNCH cell covers the requested day,
  emit the corresponding entry for that time slot.
- Do not omit a shared BREAK or LUNCH merely because its text
  appears vertically centered in another weekday's row.
- Do not duplicate BREAK or LUNCH.
- Do not invent BREAK or LUNCH when the actual timetable
  shows another activity spanning that column.

Use the exact supplied time slot.

------------------------------------------------------------
4. SUBJECT CODE ACCURACY
------------------------------------------------------------

Read subject codes directly from the timetable grid.

- Copy every character carefully.
- Distinguish similar-looking characters such as 3/G,
  0/O, 1/I, 5/S, and 6/G.
- Preserve all explicitly printed elective options.
- Preserve subject-code groups separated by slashes.
- Do not replace a printed code with a plausible code.
- Do not infer missing codes from the subject legend.

Use the subject legend only to expand the names of codes
that have already been identified in the timetable grid.

If a subject code is unreadable:
- Set subject_code to null.
- Preserve any clearly readable activity.
- Add a specific warning.

------------------------------------------------------------
5. LABORATORIES AND ACTIVITIES
------------------------------------------------------------

For laboratories:
- Preserve the printed subject code.
- Preserve the laboratory name or activity.
- Preserve lab identifiers when visible.
- Set is_lab to true when the cell represents a lab.

For non-laboratory activities:
- Preserve the exact activity name when readable.
- Do not invent a subject code.
- Set is_lab to false unless the cell clearly represents
  a laboratory session.

Do not infer laboratory duration from its subject name.

------------------------------------------------------------
6. TIME SLOT RULES
------------------------------------------------------------

Only use time_slot values from the verified list:

{slots}

Copy the time_slot string exactly.

Do not:
- Create new time intervals.
- Modify verified time boundaries.
- Merge separate time slots into one output row.
- Assign two different activities to the same time slot.
- Assign an activity to a column it does not visibly occupy.

If a cell is genuinely blank, emit no row for that column.

If the content or cell boundary is uncertain, add a warning
instead of inventing information.

------------------------------------------------------------
7. FINAL VISUAL VERIFICATION
------------------------------------------------------------

Before returning JSON, independently compare the extracted
records with the actual {day} row in the image.

Verify all of the following:

1. Every extracted entry belongs to {day}.
2. Every entry uses the verified section ID {section}.
3. Every time slot matches its physical grid column.
4. Every merged cell occupies exactly its visible periods.
5. Shared BREAK and LUNCH cells are correctly represented.
6. Every subject code matches the printed grid.
7. All printed elective options are preserved.
8. No occupied timetable period has been omitted.
9. No activity extends into an unrelated adjacent cell.
10. No subject, laboratory, or activity has been invented.

When visual evidence is insufficient, report a specific
warning rather than silently guessing.

------------------------------------------------------------
8. OUTPUT FORMAT
------------------------------------------------------------

Return ONLY valid JSON.

Use exactly this structure:

{{
  "rows": [
    {{
      "class": "{section}",
      "day_of_week": "{day}",
      "time_slot": "09:00-09:55",
      "subject_code": null,
      "activity": "Library",
      "is_lab": false,
      "lab_id": null
    }}
  ],
  "warnings": []
}}

The example above demonstrates the JSON structure ONLY.
Do not output Library unless it is actually visible in the
requested weekday's timetable row.

Return no Markdown, explanations, or text outside JSON.
"""


_ROMAN = {"I":1,"II":2,"III":3,"IV":4,"V":5,"VI":6,"VII":7,"VIII":8}


def normalize_section(raw: Any, filename: str = "") -> str | None:
    """Accept printed 'VII(A) SEMESTER' or 7A, never coordinate arrays."""
    if not isinstance(raw, str):
        return None
    s = raw.upper().strip()
    m = re.search(r'\b(VIII|VII|VI|IV|III|II|V|I)\s*\(\s*([A-Z])\s*\)', s)
    if m:
        return f'{_ROMAN[m.group(1)]}{m.group(2)}'
    m = re.search(r'\b([1-8])\s*[-( ]?\s*([A-Z])\s*\)?\b', s)
    if m:
        return f'{m.group(1)}{m.group(2)}'
    return None


def validated_header(header: Any, filename: str = "") -> tuple[str, list[str], list[str]]:
    if not isinstance(header, dict):
        raise ValueError("Header extraction did not return an object")

    warnings = (
        list(header.get("warnings") or [])
        if isinstance(header.get("warnings"), list)
        else []
    )

    section = normalize_section(header.get("class_label"))
    filename_section = normalize_section(filename)

    if filename_section and section and filename_section != section:
        raise ValueError(
            f"Section in PDF ({section}) conflicts with file name "
            f"({filename_section}); verify document"
        )

    if not section:
        if not filename_section:
            raise ValueError(
                "Section label is unreadable; cannot assign timetable records"
            )

        section = filename_section
        warnings.append(
            f"Section label unreadable: used filename hint "
            f"{section}; admin must confirm"
        )

    proposed = header.get("time_slots")

    if not isinstance(proposed, list) or not 4 <= len(proposed) <= 14:
        raise ValueError(
            "Time header missing or implausible; no timetable rows accepted"
        )

    slots = []
    previous_end = None

    for value in proposed:
        normalized = time_slot(value)

        # Handle malformed separators in printed timetable headers.
        # Example: 3:20:4:15 -> 3:20-4:15
        if normalized is None and isinstance(value, str):
            malformed = re.fullmatch(
                r"\s*(\d{1,2}):(\d{2}):(\d{1,2}):(\d{2})\s*",
                value,
            )

            if malformed:
                h1, m1, h2, m2 = malformed.groups()
                candidate = f"{h1}:{m1}-{h2}:{m2}"

                normalized = time_slot(candidate)

                if normalized:
                    warnings.append(
                        f"Printed time header '{value}' contains "
                        f"an ambiguous separator; interpreted as "
                        f"'{normalized}'. Admin must verify."
                    )

        if not normalized or normalized in slots:
            raise ValueError(
                f"Invalid/duplicate printed time header: {value!r}"
            )

        start, end = normalized.split("-")

        if previous_end is not None and start < previous_end:
            raise ValueError(
                f"Overlapping or unordered time headers near {value!r}"
            )

        previous_end = end
        slots.append(normalized)

    return section, slots, warnings



def check_day_rows(result: Any, day: str, section: str, slots: list[str]) -> tuple[list[dict],list[str]]:
    if not isinstance(result, dict) or not isinstance(result.get('rows'), list):
        raise ValueError(f'{day} extraction returned invalid rows')
    rows=[]; warnings=[]; allowed=set(slots)
    for i, row in enumerate(result['rows'], 1):
        if not isinstance(row, dict):
            warnings.append(f'{day} row {i}: non-object rejected'); continue
        if row.get('day_of_week') != day:
            warnings.append(f'{day} row {i}: incorrect day rejected'); continue
        slot=time_slot(row.get('time_slot'))
        if slot not in allowed:
            warnings.append(f'{day} row {i}: invented/unrecognized slot {row.get("time_slot")!r} rejected'); continue
        if not row.get('subject_code') and not row.get('activity'):
            warnings.append(f'{day} {slot}: empty entry rejected'); continue
        row = dict(row)
        row['class'] = section
        row['time_slot'] = slot
        rows.append(row)
    warnings.extend(f'{day}: {w}' for w in result.get('warnings', []) if isinstance(w,str))
    return rows,warnings


def extract_fullpage_days(client, model: str, document: bytes, mime_type: str, filename: str) -> dict:
    pages=render_pages(document,mime_type)
    rows=[]; warnings=[]
    for page_no,image in enumerate(pages,1):
        header = provider_json(client,model,HEADER_PROMPT,[image])
        section,slots,header_warnings=validated_header(header,filename if len(pages)==1 else '')
        warnings.extend(f'Page {page_no}: {w}' for w in header_warnings)
        for day in DAYS:
            response=provider_json(client,model,DAY_PROMPT.format(day=day,section=section,slots=', '.join(slots)),[image])
            day_rows,day_warnings=check_day_rows(response,day,section,slots)
            rows.extend(day_rows)
            warnings.extend(f'Page {page_no}: {w}' for w in day_warnings)
        if not any(r['class']==section for r in rows):
            raise ValueError(f'Page {page_no}: no timetable entries extracted')
    return {'rows':rows,'warnings':warnings}
