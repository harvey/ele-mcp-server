"""Draws the README's pictures as SVG, light and dark, from what the server really returns for the demo data in tests/.

python docs/images/build.py        (needs the package installed, and pytest)
"""

from __future__ import annotations

import asyncio
import sys
from html import escape
from pathlib import Path

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE.parents[1] / "tests"), str(HERE.parents[1] / "src")]

SANS = "-apple-system, 'Segoe UI', 'Noto Sans', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace"
THEMES = {
    "light": dict(
        ground="#F3F7F5", card="#FFFFFF", ink="#10211E", mute="#566863", line="#CDD8D4", wire="#A9BAB4",
        srv="#0B6E5F", srv_soft="#DCEFE9", on_srv="#FFFFFF", ele="#B84A17", ele_soft="#FBE8DD", on_ele="#FFFFFF",
        pan="#2459C7", pan_soft="#E1EAFB", bad="#B3352B", bad_soft="#FAE3E0",
    ),
    "dark": dict(
        ground="#0F1715", card="#17211F", ink="#E8F0ED", mute="#9BADA8", line="#2C3B37", wire="#4A5D57",
        srv="#43C9AD", srv_soft="#143730", on_srv="#0B1412", ele="#F2935F", ele_soft="#3B251A", on_ele="#0B1412",
        pan="#86ABFF", pan_soft="#1C2B4E", bad="#FF8F85", bad_soft="#41211E",
    ),
}  # fmt: skip


async def outputs() -> dict:
    """What the tools return for the demo data."""
    from test_server import SETTINGS, call, transport

    from exeter_ele_mcp.server import build_server

    server = build_server(SETTINGS, transport=transport)
    page = await call(server, "get_course_contents", course="ECM1414")
    slides = next(f for s in page["sections"] for i in s["items"] for f in i.get("files", []) if "pptx" in f["name"])
    return {
        "tools": [t.name for t in await server.list_tools()],
        "deadlines": (await call(server, "get_deadlines"))["deadlines"],
        "work": await call(server, "get_assignment", assignment="coursework 1"),
        "slides": await call(server, "read_file", url=slides["url"]),
    }


class Svg:
    """A picture in one theme. Everything is placed by hand: an SVG in a README can't measure its text."""

    def __init__(self, theme: str, w: int, h: int, label: str):
        self.c, self.w, self.h, self.label = THEMES[theme], w, h, label
        self.body: list[str] = []
        self.css: list[str] = []

    def add(self, s: str) -> None:
        self.body.append(s)

    def rect(self, x, y, w, h, fill="card", line: str | None = "line", r=12, sw=1.0, extra="") -> None:
        stroke = f'stroke="{self.c[line]}" stroke-width="{sw}"' if line else ""
        self.add(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{self.c.get(fill, fill)}" '
            f"{stroke} {extra}/>"
        )

    def text(self, x, y, s, size=15, fill="ink", weight=400, anchor="start", mono=False, extra="") -> None:
        cls = "m" if mono else "s"
        self.add(
            f'<text class="{cls}" x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{self.c[fill]}" '
            f'text-anchor="{anchor}" {extra}>{escape(str(s))}</text>'
        )

    def pill(self, x, y, s, fill, ink, w, h=24, size=13, mono=False, weight=600) -> None:
        self.rect(x, y, w, h, fill, None, h / 2)
        self.text(x + w / 2, y + h / 2 + size * 0.35, s, size, ink, weight, "middle", mono)

    def wire(self, d: str, color="wire", arrow=True) -> None:
        end = f'marker-end="url(#a-{color})"' if arrow else ""
        self.add(f'<path d="{d}" fill="none" stroke="{self.c[color]}" stroke-width="2" stroke-linejoin="round" {end}/>')

    def keyframes(self, name: str, total: float, steps: list[tuple[float, str]]) -> None:
        frames = "".join(f"{100 * t / total:.2f}%{{{css}}}" for t, css in steps)
        self.css.append(f"@keyframes {name}{{{frames}}}.{name}{{animation:{name} {total}s linear infinite}}")

    def show(self, name: str, total: float, t0: float, t1: float, fade=0.35) -> None:
        """Visible from t0 to t1 of each round. Without animation it is simply there."""
        off, on = "opacity:0", "opacity:1"
        self.keyframes(name, total, [(0, off), (t0, off), (t0 + fade, on), (t1 - fade, on), (t1, off), (total, off)])

    def save(self, path: Path) -> None:
        heads = "".join(
            f'<marker id="a-{k}" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" '
            f'orient="auto"><path d="M1 1 9 5 1 9" fill="none" stroke="{self.c[k]}" stroke-width="1.8"/></marker>'
            for k in ("wire", "srv", "pan")
        )
        style = f".s{{font-family:{SANS}}}.m{{font-family:{MONO}}}" + "".join(self.css)
        style += "@media (prefers-reduced-motion:reduce){*{animation:none!important}}"
        ground = f'<rect x=".5" y=".5" width="{self.w - 1}" height="{self.h - 1}" rx="16" fill="{self.c["ground"]}" '
        ground += f'stroke="{self.c["line"]}"/>'
        path.write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" role="img" '
            f'aria-label="{escape(self.label)}"><title>{escape(self.label)}</title><style>{style}</style>'
            f"<defs>{heads}</defs>{ground}\n" + "\n".join(self.body) + "\n</svg>\n",
            encoding="utf-8",
            newline="\n",
        )


def flow(theme: str, out: dict) -> Svg:
    """One question on its way through, as a loop."""
    s = Svg(theme, 960, 500, "A student's question goes to the assistant, which asks the server, which reads ELE")
    work = out["work"]
    mark = work["gradebook"]["percentage"].split(".")[0]
    weight, adds = (
        work["gradebook"]["weight"].split(".")[0],
        work["gradebook"]["contribution_to_total"].replace("0 %", "%"),
    )
    end, y = 13.0, 114

    s.rect(24, 28, 322, 372)
    s.text(44, 58, "Exeter AI Assistant", 17, weight=650)
    s.text(44, 78, "or any app that supports MCP", 13, "mute")
    s.wire(f"M346 {y}H446", "wire")
    s.wire(f"M682 {y}H786", "wire")
    s.wire(f"M682 {y}h40a12 12 0 0 1 12 12V204a12 12 0 0 0 12 12H786", "line")
    s.wire(f"M722 {y}a12 12 0 0 1 12 12V318a12 12 0 0 0 12 12H786", "line", arrow=False)
    s.text(396, y - 26, "MCP", 13, "mute", 600, "middle")
    s.text(734, y - 26, "as the student", 13, "mute", 600, "middle")

    s.rect(448, 28, 234, 372, line="srv", sw=2)
    s.text(466, 58, "ELE MCP server", 17, weight=650)
    s.text(466, 78, "read-only", 13, "srv", 600)
    named = ["get_assignment", "get_deadlines", "get_grades", "read_file", "get_module_assessment", "get_exams"]
    assert set(named) <= set(out["tools"])
    for i, name in enumerate(named):
        s.text(470, y + 5 + i * 36, name, 14, "ink", mono=True)
    s.add('<g class="row">')
    s.rect(458, y - 17, 214, 34, "srv", None, 8)
    s.text(470, y + 5, named[0], 14, "on_srv", 600, mono=True)
    s.add("</g>")
    s.text(470, y + 5 + 6 * 36, f"and {len(out['tools']) - len(named)} more", 14, "mute")
    s.text(565, 384, "Stores nothing", 13, "mute", 600, "middle")

    for i, (name, l1, l2) in enumerate(
        [("ELE", "marks, feedback,", "files, deadlines"), ("Study Guide", "how much each", "piece is worth"),
         ("MyTimetable", "classes", "and exams")]
    ):  # fmt: skip
        top = 58 + i * 116
        s.rect(788, top, 148, 98)
        s.text(804, top + 30, name, 17, weight=650)
        s.text(804, top + 54, l1, 13, "mute")
        s.text(804, top + 72, l2, 13, "mute")
    s.add('<g class="ele">')
    s.rect(788, 58, 148, 98, "none", "ele", sw=2.5)
    s.add("</g>")

    s.add('<g class="ask">')
    s.rect(84, 98, 246, 62, "srv", None, 14)
    s.text(100, 124, "What did I get for Coursework 1,", 14.5, "on_srv")
    s.text(100, 145, "and how much is it worth?", 14.5, "on_srv")
    s.add('</g><g class="tool">')
    s.text(44, 188, "Asking", 13, "mute")
    s.pill(92, 173, "get_assignment", "srv_soft", "srv", 134, mono=True)
    s.add('</g><g class="answer">')
    s.rect(40, 212, 286, 168, "ground", "line", 14)
    s.text(58, 242, f"You got {mark} out of 100.", 17, weight=650)
    s.text(58, 270, f"It's worth {weight}% of the module,", 14.5)
    s.text(58, 291, f"so it adds {adds.replace(' ', '')} to your total.", 14.5)
    s.text(58, 319, f"Feedback: “{work['feedback']['comments'][0]}”", 14.5)
    s.text(58, 354, "Coursework 1 on ELE ↗", 14, "srv", 600)
    s.add("</g>")

    ease = "animation-timing-function:cubic-bezier(.45,0,.3,1)"

    def trip(name: str, t0: float, t1: float, x0: int, x1: int, card: bool) -> None:
        at0, at1 = f"transform:translate({x0}px,{y}px)", f"transform:translate({x1}px,{y}px)"
        s.keyframes(name, end, [
            (0, f"opacity:0;{at0}"), (t0 - 0.01, f"opacity:0;{at0}"), (t0, f"opacity:1;{at0};{ease}"),
            (t1, f"opacity:1;{at1}"), (t1 + 0.15, f"opacity:0;{at1}"), (end, f"opacity:0;{at1}"),
        ])  # fmt: skip
        s.add(f'<g class="{name}" opacity="0">')
        if card:
            s.rect(-23, -16, 46, 32, "ele", None, 7)
            s.text(0, 6, mark, 17, "on_ele", 700, "middle")
        else:
            s.add(f'<circle r="12" fill="{s.c["srv"]}" opacity=".25"/><circle r="6.5" fill="{s.c["srv"]}"/>')
        s.add("</g>")

    last = end - 0.5
    s.show("ask", end, 0.4, last)
    s.show("tool", end, 1.9, last)
    trip("go1", 2.6, 3.5, 350, 440, False)
    s.show("row", end, 3.4, last)
    trip("go2", 4.2, 5.1, 688, 780, False)
    s.show("ele", end, 5.0, last)
    trip("back2", 5.9, 6.8, 762, 708, True)
    trip("back1", 7.4, 8.3, 422, 372, True)
    s.show("answer", end, 8.4, last)

    steps = [
        ("Student asks", 0.4),
        ("Assistant picks a tool", 1.9),
        ("Server reads ELE", 4.0),
        ("Answer, with its source", 8.4),
    ]
    x = 24
    for i, ((words, t0), w) in enumerate(zip(steps, (186, 248, 210, 244), strict=True)):
        s.add(f'<circle cx="{x + 15}" cy="450" r="14" fill="{s.c["card"]}" stroke="{s.c["line"]}"/>')
        s.text(x + 15, 455, i + 1, 14, "mute", 700, "middle")
        s.add(f'<g class="s{i}"><circle cx="{x + 15}" cy="450" r="14.5" fill="{s.c["srv"]}"/>')
        s.text(x + 15, 455, i + 1, 14, "on_srv", 700, "middle")
        s.add("</g>")
        s.text(x + 40, 455, words, 15, weight=600)
        s.show(f"s{i}", end, t0, last)
        x += w
    return s


def setup(theme: str, out: dict) -> Svg:
    """The recommended setup: two connectors."""
    s = Svg(
        theme,
        960,
        424,
        "The assistant uses two connectors: this server for ELE and Exeter data, Panopto's own for lectures",
    )
    s.rect(24, 112, 230, 166)
    s.text(44, 146, "Exeter AI Assistant", 18, weight=650)
    s.text(44, 174, "Amazon Quick, or any", 14, "mute")
    s.text(44, 194, "app that supports MCP", 14, "mute")
    s.text(44, 236, "Each student signs in", 14, "ink", 600)
    s.text(44, 256, "as themselves", 14, "ink", 600)
    s.wire("M254 178h36a12 12 0 0 0 12-12V146a12 12 0 0 1 12-12h32", "srv")
    s.wire("M254 208h36a12 12 0 0 1 12 12V322a12 12 0 0 0 12 12h32", "pan")

    s.rect(348, 28, 290, 212, line="srv", sw=2)
    s.pill(368, 48, "This repository", "srv_soft", "srv", 122)
    s.text(368, 104, "ELE MCP server", 20, weight=650)
    for i, line in enumerate(
        [
            f"{len(out['tools'])} read-only tools",
            "Reads PDF, PowerPoint, Word, Excel",
            "One small container",
            "No database, stores nothing",
        ]
    ):
        s.text(368, 136 + i * 25, line, 14.5, "mute")
    s.rect(348, 272, 290, 124, line="pan", sw=2)
    s.pill(368, 290, "Made and hosted by Panopto", "pan_soft", "pan", 206)
    s.text(368, 346, "Panopto MCP server", 20, weight=650)
    s.text(368, 374, "Searches what was said in lectures", 14.5, "mute")

    for i, (name, what) in enumerate(
        [
            ("ELE", "Deadlines, marks, briefs, slides"),
            ("Study Guide", "Assessment weightings"),
            ("MyTimetable", "Classes and exams"),
        ]
    ):
        top = 28 + i * 74
        s.wire(f"M638 {top + 32}H694", "srv")
        s.rect(696, top, 240, 64)
        s.text(714, top + 27, name, 16, weight=650)
        s.text(714, top + 48, what, 13.5, "mute")
    s.wire("M638 334H694", "pan")
    s.rect(696, 302, 240, 64)
    s.text(714, 329, "Panopto", 16, weight=650)
    s.text(714, 350, "Lecture recordings", 13.5, "mute")
    return s


def example(theme: str, h: int, label: str, ask: list[str], tool: str, tool_w: int, note: list[str]) -> Svg:
    """The left side of an example: what was asked, and the tool that answers it."""
    s = Svg(theme, 960, h, label)
    s.rect(24, 28, 300, 24 + 23 * len(ask), "srv", None, 14)
    for i, line in enumerate(ask):
        s.text(42, 57 + i * 23, line, 17, "on_srv", 600)
    y = 28 + 24 + 23 * len(ask) + 20
    s.pill(24, y, tool, "srv_soft", "srv", tool_w, 30, 14, mono=True)
    for i, line in enumerate(note):
        s.text(26, y + 58 + i * 21, line, 14, "mute")
    s.rect(352, 28, 584, h - 56)
    return s


def deadlines(theme: str, out: dict) -> Svg:
    rows = out["deadlines"]
    s = example(
        theme,
        56 + 66 * len(rows),
        "Example: what have I got due?",
        ["What have I got due?"],
        "get_deadlines()",
        148,
        ["Everything still to do, soonest", "first, across every module."],
    )
    for i, d in enumerate(rows):
        y, days = 28 + i * 66, round(d["due"]["days_left"])
        if i:
            s.add(f'<path d="M352 {y}H936" stroke="{s.c["line"]}"/>')
        s.text(374, y + 29, d["name"].removesuffix(" is due"), 16, weight=650)
        s.text(374, y + 50, f"{d['course'].split('_')[0]}  ·  {d['to_do'] or 'Nothing left to do'}", 13.5, "mute")
        s.text(780, y + 38, d["due"]["local"].rsplit(" ", 2)[0], 14, "mute", anchor="end")
        late, done = bool(d.get("overdue")), not d["to_do"]
        words = f"{-days} days late" if late else f"in {days} days"
        s.pill(800, y + 20, words, "bad_soft" if late else "ground" if done else "srv_soft",
               "bad" if late else "mute" if done else "srv", 114, 26, 13.5)  # fmt: skip
    return s


def grade(theme: str, out: dict) -> Svg:
    w = out["work"]
    g, brief = w["gradebook"], w["brief_file_text"][0]
    s = example(
        theme,
        304,
        "Example: what did I get, and how much is it worth?",
        ["What did I get for", "Coursework 1, and how", "much is it worth?"],
        'get_assignment("coursework 1")',
        278,
        ["Mark, weighting, feedback and", "the brief's own text, in one call."],
    )
    mark, weight, adds = (float(g[k].rstrip(" %")) for k in ("percentage", "weight", "contribution_to_total"))
    s.text(374, 60, w["name"], 16, weight=650)
    s.text(374, 116, f"{mark:.0f}", 50, weight=700)
    s.text(436, 116, f"out of {w['max_grade']}", 16, "mute")
    s.text(914, 94, f"{weight:.0f}% of the module", 15, "ink", 600, "end")
    s.text(914, 116, f"adds {adds:.1f}% to the total", 14, "mute", anchor="end")
    s.rect(374, 134, 540, 10, "line", None, 5)
    s.rect(374, 134, 5.4 * mark, 10, "srv", None, 5)
    s.add(f'<path d="M374 166H914" stroke="{s.c["line"]}"/>')
    s.text(374, 194, "Feedback", 13.5, "mute", 600)
    s.text(470, 194, f"“{w['feedback']['comments'][0]}”  and {w['feedback']['feedback_files'][0]['name']}", 14.5)
    last = [x for x in brief["text"].splitlines() if x.strip()][-1]
    s.text(374, 226, "Brief", 13.5, "mute", 600)
    s.text(470, 226, f"{brief['file']}, {brief['pages_total']} pages read:", 14.5)
    s.text(470, 248, f"“{last}”", 14.5)
    return s


def slides(theme: str, out: dict) -> Svg:
    f = out["slides"]
    s = example(
        theme,
        264,
        "Example: go through the week 1 slides with me",
        ["Go through the week 1", "slides with me."],
        "read_file(week1.pptx)",
        200,
        ["Text, tables and speaker notes,", "slide by slide."],
    )
    parts = [p.split(" ---\n", 1)[1].splitlines() for p in f["text"].split("--- slide ")[1:]]
    for i, lines in enumerate(parts[:2]):
        x = 374 + i * 276
        s.rect(x, 50, 264, 164, "ground", "line", 10)
        s.text(x + 18, 80, lines[0].lstrip("# "), 17, weight=650)
        y = 110
        for line in lines[1:]:
            if line.startswith("[Speaker notes] "):
                s.rect(x + 12, y + 8, 240, 50, "srv_soft", None, 8)
                s.text(x + 24, y + 28, "Speaker notes", 12.5, "srv", 650)
                s.text(x + 24, y + 47, line.removeprefix("[Speaker notes] "), 13.5)
            elif " | " in line:
                for j, cell in enumerate(line.split(" | ")):
                    s.text(x + 18 + j * 120, y, cell, 14, "mute" if y == 110 else "ink", 600 if y == 110 else 400)
                if y == 110:
                    s.add(f'<path d="M{x + 18} {y + 10}H{x + 246}" stroke="{s.c["line"]}"/>')
            else:
                s.text(x + 18, y, "•  " + line.removeprefix("- "), 14)
            y += 28
    return s


def main() -> None:
    out = asyncio.run(outputs())
    for draw in (flow, setup, deadlines, grade, slides):
        for theme in THEMES:
            draw(theme, out).save(HERE / f"{draw.__name__}-{theme}.svg")
    print("drawn from", len(out["tools"]), "tools")


if __name__ == "__main__":
    main()
