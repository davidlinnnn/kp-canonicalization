"""#440: random Markdown through markdown-parse, the real mapper's build and its validate. Each
document either is rejected with a declared source failure or passes validate with every word of
its source in a block or an omitted range on that word's line. The words are unique sentinels,
so the check reads text, not line numbers: a block that keeps its lines and loses its words
(row 1 of #440's table) fails it."""

import asyncio
import os
import random
import re

from kp_canonicalization.methods import markdown_mapping as mapping
from kp_canonicalization.methods import markdown_parse
from kp_canonicalization.stages import ProcessingFailure
from tests.test_markdown_mapping import processed

SEED = 440
# 50,000 for #440's acceptance (docs/validation/440); a smaller count where time matters
COUNT = int(os.environ.get("KP_MARKDOWN_FUZZ_COUNT", "50000"))
SOURCE_FAILURES = {"NESTING_LIMIT_EXCEEDED"}
WORD = "\0word\0"  # replaced by a unique sentinel
LINE_END = re.compile(r"\r\n|\r|\n")
SENTINEL = re.compile(r"zq\d{5}x")
ATOMS = [
    # the review's alphabet
    "- ", "> ", "1. ", "* ", "  ", "\t", "#", "# ", "![a](x.png)", "[l]", "[l]: /u", "[^f]: ",
    "<!-- c -->", "<img src=x>", "|a|b|\n|-|-|\n", "```\n", "---\n", "===\n", "\n", "\n\n", "*",
    "_", "`", "[", "]", "(", ")", "\\", "<", ">", "&amp;", "\r", "\r\n", "\x00", "﻿",
    "    ", "[l]: <a b> 'title'\n", "  \n", "| ", "- [ ] ", "+ ",
    # white space str.strip removes that is no space or tab
    " ", "　", " ", "\u0085", "\x0b", "\x0c", " \n", "　\n",
    # nesting of ten and more, and past the limit
    "- " * 10, "> " * 12, "> - " * 6, "".join("  " * i + "- n\n" for i in range(12)),
    "- " * 101, "> " * 101,
    # a tab after a quote marker
    "> \t", ">\t", "> \t+", ">\t\t",
    # front matter's forms
    "---\na: 1\n---\n", "---\na: 1\n...\n", "---|\n", "...\n", "--- x\n",
    # link definitions
    "[d]: /target\n", "[D]:\n  /t\n  'T'\n",
    # words
    WORD, WORD, WORD, WORD, WORD, WORD,
]  # fmt: skip


def document(rng: random.Random) -> str:
    atoms = [rng.choice(ATOMS) for _ in range(rng.randint(1, 30))]
    if rng.random() < 0.1:
        atoms.insert(0, rng.choice(["---\n", "---\nk: v\n", "---|\n"]))
    count = iter(range(100_000))
    return "".join(f"zq{next(count):05d}x" if atom == WORD else atom for atom in atoms)


def lost_words(content: dict, source: str) -> list[str]:
    """The sentinels of `source` that no block holding their line says and no omitted range
    covers (text, markdown, alt, title, target or a grid cell)."""
    lines = LINE_END.split(source.replace("\0", "�"))
    said: dict[int, str] = {}
    omitted: set[int] = set()
    for entry in content["blocks"] + content["omitted"]:
        held = {
            n for loc in entry["locators"] for n in range(loc["line_start"], loc["line_end"] + 1)
        }
        if entry in content["omitted"]:
            omitted |= held
            continue
        cells = [c["text"] for c in entry.get("grid", {}).get("cells", [])]
        words = " ".join([*(entry.get(k) or "" for k in ("text", "markdown", "alt", "title",
                                                         "source_target")), *cells])  # fmt: skip
        for n in held:
            said[n] = said.get(n, "") + " " + words
    return [
        word
        for n, line in enumerate(lines, 1)
        if n not in omitted
        for word in SENTINEL.findall(line)
        if word not in said.get(n, "")
    ]


async def outcome(source: str) -> str:
    """ "ok", a declared source failure's reason, or what went wrong."""
    main = source.encode()
    try:
        parse, result, store = processed(main, {})
    except ProcessingFailure as e:
        return e.reason if e.reason in SOURCE_FAILURES else f"parse failed {e.reason}"
    content = await mapping.build(result, parse, store)
    if any(not b["locators"] for b in content["blocks"]):
        return "a block without a locator"
    try:
        await mapping.validate(content, main, store)
    except ProcessingFailure as e:
        return f"validate failed {e.metadata}"
    lost = lost_words(content, source)
    return f"lost {lost}" if lost else "ok"


def run(count: int, seed: int = SEED) -> tuple[dict[str, int], dict[str, str]]:
    """Outcome counts, and the first document of each unexpected outcome."""
    rng, counts, first = random.Random(seed), {}, {}

    async def all_of() -> None:
        for _ in range(count):
            source = document(rng)
            try:
                got = await outcome(source)
            except Exception as e:  # noqa: BLE001: any other exception is a finding
                got = f"{type(e).__name__}"
            key = got if got == "ok" or got in SOURCE_FAILURES else got.split(" [")[0][:40]
            counts[key] = counts.get(key, 0) + 1
            if key != "ok" and key not in SOURCE_FAILURES:
                first.setdefault(key, source)

    asyncio.run(all_of())
    return counts, first


def test_random_documents_validate_with_every_word_delivered_or_fail_as_declared():
    counts, first = run(COUNT)
    assert sum(counts.values()) == COUNT
    assert first == {}
    assert counts.get("ok", 0) > COUNT // 2
    assert counts.get("NESTING_LIMIT_EXCEEDED", 0) > 0  # the alphabet reaches the limit


def test_control_at_markdown_its_default_cap_the_words_check_sees_row_1(monkeypatch):
    parser = markdown_parse._parser

    def capped():
        md = parser()
        md.options["maxNesting"] = 20
        return md

    monkeypatch.setattr(markdown_parse, "_parser", capped)
    counts, first = run(2000)
    assert any(key.startswith("lost") for key in first)
