"""Assessment weights from the University's older public module descriptors (no login needed).

The fallback for a module Study Guide doesn't have (see study_guide.py): from 2026/7 these pages are no longer updated.

ELE's gradebook often doesn't show weightings, so "how much was it worth?" needs another source. Each module's
public descriptor page lists its summative assessments and their "% of Credit". The current academic year's page
is usually empty, so earlier years are tried in turn, and the answer says which year it used.
"""

from __future__ import annotations

import re
from datetime import date

import httpx
from bs4 import BeautifulSoup

DEFAULT_URL = "https://www.exeter.ac.uk/study/studyinformation/modules/info/"
CODE_RE = re.compile(r"(?<![A-Z0-9])([A-Z]{3}\d{4})(?!\d)")


class DescriptorError(Exception):
    pass


def module_code(text: str | None) -> str | None:
    """ECM2414 from "ECM2414", "ecm2414" or a shortname like "ECM2414_A_1_202627"."""
    m = CODE_RE.search((text or "").upper())
    return m.group(1) if m else None


def academic_years(today: date, count: int = 3) -> list[str]:
    """The descriptor site's year labels, newest first: 2026/7, 2025/6, ... (a year starts in August)."""
    start = today.year if today.month >= 8 else today.year - 1
    return [f"{y}/{(y + 1) % 10}" for y in range(start, start - count, -1)]


def _rows(table) -> list[list[str]]:
    return [[" ".join(c.get_text(" ").split()) for c in tr.find_all(["th", "td"])] for tr in table.select("tr")]


def _number(text: str) -> float | int | None:
    try:
        n = float(text.replace("%", "").strip())
    except ValueError:
        return None
    return int(n) if n.is_integer() else n


def parse(html: str) -> dict | None:
    """The assessment parts of a descriptor page, or None when it has none (unpublished or unknown module)."""
    soup = BeautifulSoup(html, "html.parser")
    split: dict[str, float | int] = {}
    assessments: list[dict] = []
    for table in soup.select("table"):
        rows = _rows(table)
        flat = [c for r in rows for c in r]
        header = rows[0] if rows else []
        if "% of Credit" in header and "Form of Assessment" in header:
            i_form, i_pct = header.index("Form of Assessment"), header.index("% of Credit")
            i_size = next((i for i, h in enumerate(header) if h.startswith("Size of Assessment")), None)
            for r in rows[1:]:
                if len(r) > max(i_form, i_pct) and r[i_form]:
                    assessments.append(
                        {
                            "assessment": r[i_form],
                            "percent_of_module": _number(r[i_pct]),
                            "size": r[i_size] if i_size is not None and i_size < len(r) else None,
                        }
                    )
        elif "Coursework" in flat and "Written Exams" in flat:  # the summary: Coursework | 40 | Written Exams | 60
            for name, value in zip(flat[::2], flat[1::2], strict=False):
                if (n := _number(value)) is not None:
                    split[name] = n
    if not assessments and not split:
        return None
    title = soup.select_one("h1")
    return {"title": title.get_text(" ", strip=True) if title else None, "split": split, "assessments": assessments}


async def module_assessment(http: httpx.AsyncClient, base_url: str, code: str, today: date) -> dict:
    tried = []
    for ay in academic_years(today):
        tried.append(ay)
        try:
            resp = await http.get(base_url, params={"moduleCode": code, "ay": ay, "sys": "1"})
        except httpx.HTTPError as exc:
            raise DescriptorError(f"The module descriptor site could not be reached ({type(exc).__name__}).") from exc
        if resp.status_code != 200:
            continue
        found = parse(resp.text)
        if found:
            return {
                "module": code,
                "academic_year": ay,
                "current_year": ay == tried[0],
                **found,
                "url": str(resp.url),
                "note": "From the University's older module descriptors. If current_year is false these are an earlier "
                "year's weights and may have changed: say which year they come from.",
            }
    raise DescriptorError(f"No published module descriptor with assessment details for {code} ({', '.join(tried)}).")
