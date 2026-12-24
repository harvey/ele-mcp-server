"""This year's assessment weights from Exeter's Study Guide (public, no login needed).

Study Guide (run on TimeEdit) replaced the University's own module pages from 2026/7, so those pages no longer have
the current year. This reads the JSON request the Study Guide page makes for itself. It isn't a documented API, so
anything unexpected in the answer counts as "not found" and the caller falls back to the older module descriptors.
"""

from __future__ import annotations

import re
from datetime import date

import httpx

DEFAULT_URL = "https://uk-exeter.studyguide.timeedit.net"
KINDS = {
    "CRW": "Coursework",
    "EXA": "Exam",
    "PRA": "Practical",
    "SETE": "Set exercises",
    "PAR": "Participation",
}


def study_year(today: date) -> str:
    """Study Guide's label for the current academic year, e.g. 2026-27 (a year starts in August)."""
    start = today.year if today.month >= 8 else today.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def _number(text: str | None) -> float | int | None:
    try:
        n = float(text or "")
    except ValueError:
        return None
    return int(n) if n.is_integer() else n


def _length(hours: str | None, minutes: str | None) -> str | None:
    parts = [(_number(hours), "hour"), (_number(minutes), "minute")]
    return " ".join(f"{n} {unit}{'' if n == 1 else 's'}" for n, unit in parts if n) or None


def parse(data: dict, code: str) -> dict | None:
    """The summative assessments and their weights, or None when the module lists none."""
    split: dict[str, float | int] = {}
    assessments: list[dict] = []
    for entry in data["data"].get("assessments") or []:
        item = entry["assessment"]
        values = {v["name"]: (v.get("values") or [None])[0] for v in item["values"]}
        weight = _number(values.get("weighting"))
        if values.get("Assessment_Type") != "SUMMATIVE" or weight is None:
            continue
        # Named like "ECM2433-SUMMATIVE-Portfolio-001": the middle says what kind of coursework or exam it is.
        detail = re.sub(rf"^{re.escape(code)}-SUMMATIVE-|-\d+$", "", item["names"][0]["value"])
        kind = KINDS.get(item["type"], detail)
        split[kind] = split.get(kind, 0) + weight
        assessments.append(
            {
                "assessment": kind if detail in (kind, "Examination", "Various") else f"{kind}: {detail}",
                "percent_of_module": weight,
                "size": _length(values.get("Duration_Hrs"), values.get("Duration_Mins")),
            }
        )
    if not assessments:
        return None
    names = data["data"].get("names") or data.get("names") or []
    title = names[0].get("value") if names else None
    return {"title": f"{code} | {title}" if title else code, "split": split, "assessments": assessments}


async def module_assessment(http: httpx.AsyncClient, base_url: str, code: str, today: date) -> dict | None:
    year = study_year(today)
    base = base_url.rstrip("/")
    try:
        resp = await http.get(f"{base}/api/product", params={"year": year, "code": code, "type": "MODULE"})
        resp.raise_for_status()
        data = resp.json()  # null for a module it doesn't have
        found = parse(data, code) if data else None
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None
    if not found:
        return None
    return {
        "module": code,
        "academic_year": f"{year[:4]}/{year[-1]}",
        "current_year": True,
        **found,
        "url": f"{base}/modules/{code}?tab=assessment&year={year}",
        "note": "From Exeter's Study Guide, for the current academic year. Coursework listed as one item can still "
        "be made of several pieces: the assignment brief says how it is split.",
    }
