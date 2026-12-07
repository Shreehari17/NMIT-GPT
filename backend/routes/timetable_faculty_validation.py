"""Validate reviewed timetable faculty mappings.

Pure validation only. No database connections or writes.
"""

import re


def required_text(value, field, limit):
    if not isinstance(value, str):
        raise ValueError(f"Invalid {field}.")

    value = value.strip()

    if not value or len(value) > limit:
        raise ValueError(f"Missing or oversized {field}.")

    if re.search(r"[\x00-\x1f\x7f]", value):
        raise ValueError(f"Control characters in {field}.")

    if re.search(r"REVIEW\s+REQUIRED", value, re.I):
        raise ValueError(f"Unresolved {field}.")

    return value


def validate_faculty_assignments(
    section,
    resolved_subjects,
    faculty_rows,
    confirmed=False,
):
    if not confirmed:
        raise ValueError(
            "Faculty assignments require explicit admin confirmation."
        )

    if not isinstance(section, str) or not re.fullmatch(
        r"[0-9]{1,2}[A-Z]", section
    ):
        raise ValueError("Invalid section.")

    if not isinstance(resolved_subjects, list) or not (
        1 <= len(resolved_subjects) <= 100
    ):
        raise ValueError("Expected 1 to 100 subjects.")

    valid_ids = {
        row["faculty_id"]
        for row in faculty_rows
        if isinstance(row, dict)
        and isinstance(row.get("faculty_id"), str)
    }

    validated = []
    special_entries = []
    seen_assignments = set()
    seen_codes = set()

    for subject in resolved_subjects:
        if not isinstance(subject, dict):
            raise ValueError("Invalid subject entry.")

        code = required_text(
            subject.get("code"), "subject code", 80
        )
        name = required_text(
            subject.get("name"), f"subject name for {code}", 200
        )
        initials = required_text(
            subject.get("initials"),
            f"subject initials for {code}", 60
        )

        room = subject.get("room") or ""
        if not isinstance(room, str) or len(room) > 200:
            raise ValueError(f"Invalid room for {code}.")

        room = room.strip()

        if re.search(r"[\x00-\x1f\x7f]", room):
            raise ValueError(f"Invalid room for {code}.")

        if re.search(r"REVIEW\s+REQUIRED", room, re.I):
            raise ValueError(f"Unresolved room for {code}.")

        if code in seen_codes:
            raise ValueError(f"Duplicate subject code: {code}")

        seen_codes.add(code)

        assignments = subject.get("assignments")

        if not isinstance(assignments, list) or not (
            1 <= len(assignments) <= 30
        ):
            raise ValueError(
                f"Invalid number of assignments for {code}."
            )

        special_count = 0

        for assignment in assignments:
            if not isinstance(assignment, dict):
                raise ValueError(
                    f"Invalid assignment for {code}."
                )

            faculty_text = required_text(
                assignment.get("faculty"),
                f"faculty text for {code}",
                200,
            )

            is_all_faculty = (
                faculty_text.casefold() == "all faculty"
            )

            if is_all_faculty:
                if assignment.get("status") != "all_faculty":
                    raise ValueError(
                        f"Inconsistent All Faculty status for {code}."
                    )

                if (
                    assignment.get("faculty_id") is not None
                    or assignment.get("selected_faculty_id") is not None
                    or assignment.get("batch") is not None
                ):
                    raise ValueError(
                        f"All Faculty cannot have an individual assignment: {code}"
                    )

                special_count += 1
                continue

            if assignment.get("status") == "all_faculty":
                raise ValueError(
                    f"Invalid All Faculty status for {code}."
                )

            # Explicit override wins, including null / cleared.
            faculty_id = (
                assignment["selected_faculty_id"]
                if "selected_faculty_id" in assignment
                else assignment.get("faculty_id")
            )

            if (
                not isinstance(faculty_id, str)
                or faculty_id not in valid_ids
            ):
                raise ValueError(
                    f"Unresolved or invalid faculty assignment: "
                    f"{code} / {faculty_text}"
                )

            batch = assignment.get("batch")

            if batch is not None:
                if not isinstance(batch, str) or not re.fullmatch(
                    r"[A-Z][0-9]+", batch
                ):
                    raise ValueError(
                        f"Invalid batch for {code}."
                    )

            target_class = (
                f"{section}-{batch}" if batch else section
            )

            key = (code, target_class, faculty_id)

            if key in seen_assignments:
                raise ValueError(
                    f"Duplicate faculty assignment: {key}"
                )

            seen_assignments.add(key)

            validated.append({
                "subject_code": code,
                "subject_name": name,
                "subject_initials": initials,
                "class": target_class,
                "faculty_id": faculty_id,
                "classroom": room or None,
                # A room name is not a verified lab FK.
                "lab_id": None,
            })

        if special_count:
            if len(assignments) != 1:
                raise ValueError(
                    f"All Faculty cannot be mixed with individual assignments: {code}"
                )
            special_entries.append(code)

    return {
        "assignments": validated,
        "special_entries": special_entries,
    }
