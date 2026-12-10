"""DEV fake of the Document Summary's model (#155): answers each step from its own request, so
the whole pipeline runs in process. Its map sentences are word runs of the section's text, its
judge supports what judge(sentence) says, its repair returns rewrite(sentence), and its reduce
turns the first statements into the overview, each citing its own statement."""

import asyncio
import itertools
import json
import re
from collections import Counter
from collections.abc import Callable, Iterator
from typing import Any

from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.labels import DocItemLabel

from kp_canonicalization.methods import DocumentItem, MethodOutput, document_summary
from kp_canonicalization.ports.inference import Completion, FakeInference, completion
from kp_canonicalization.stages import (
    ChunkInput,
    EnrichInput,
    OutcomeRef,
    OverviewInput,
    Ports,
    Runtime,
    summary,
)

WORDS_PER_SENTENCE = 12
MAX_SENTENCE = 300  # characters


def step(request: dict[str, Any]) -> str:
    return request["response_format"]["json_schema"]["name"]


def prompt(request: dict[str, Any]) -> str:
    return request["messages"][0]["content"]


def section_texts(text: str) -> dict[str, str]:
    return dict(re.findall(r'<section id="(S\d+)" heading="[^"]*">\n(.*?)\n</section>', text, re.S))


def targets(text: str) -> dict[str, int]:
    return {k: int(n) for k, n in re.findall(r"^- (S\d+): (\d+) sentence\(s\)$", text, re.M)}


def sentences(text: str) -> list[str]:
    """The sentences a verify request judges, or the one a repair request rewrites."""
    found = re.findall(r'<sentence n="\d+">(.*?)</sentence>', text, re.S)
    return found or re.findall(r"<sentence>(.*?)</sentence>", text, re.S)


def statements(text: str) -> list[str]:
    return re.findall(r"^\[\d+\] \(.*?\) (.*)$", text, re.M)


def map_sentences(text: str, count: int) -> list[str]:
    words = text.split()
    runs = [words[i : i + WORDS_PER_SENTENCE] for i in range(0, len(words), WORDS_PER_SENTENCE)]
    # a word run of text without spaces could be a whole section
    return [" ".join(run)[:MAX_SENTENCE] for run in runs[:count]]


def answer(
    request: dict[str, Any],
    judge: Callable[[str], bool] = lambda sentence: True,
    rewrite: Callable[[str], str] = lambda sentence: sentence,
) -> dict[str, Any]:
    text = prompt(request)
    match step(request):
        case "map":
            texts = section_texts(text)
            return {"sections": [{"id": k, "sentences": map_sentences(texts[k], n)}
                                 for k, n in targets(text).items()]}  # fmt: skip
        case "verify":
            return {"verdicts": [{"n": n, "supported": judge(s), "reason": f"judged {n}"}
                                 for n, s in enumerate(sentences(text), 1)]}  # fmt: skip
        case "repair":
            (sentence,) = sentences(text)
            return {"quotes": [], "sentence": rewrite(sentence)}
        case "reduce":
            (target,) = re.findall(r"in at most (\d+) sentences", text)
            chosen = statements(text)[: int(target)]
            return {"sentences": [{"text": s, "sources": [n]} for n, s in enumerate(chosen, 1)]}
        case "guide":  # #401: a kind and points, inside its bounds
            return {"kind": "fake document", "points": ["its subject", "its key facts"]}
        case "opening":  # #401: the first statement as the second opening
            return {"sentences": [{"text": statements(text)[0], "sources": [1]}]}
    raise ValueError(f"unknown step {step(request)}")


def fake_llm(
    judge: Callable[[str], bool] = lambda sentence: True,
    rewrite: Callable[[str], str] = lambda sentence: sentence,
) -> FakeInference:
    return FakeInference(lambda request: reply(answer(request, judge, rewrite)))


def reply(body: dict[str, Any]) -> Completion:
    return completion(json.dumps(body))


async def summarize_all(
    ports: Ports, runtime: Runtime, input: EnrichInput, complete: bool = True
) -> list[OutcomeRef]:
    """The summary Activities in workflow order, without Temporal: sections, every chunk, then
    the overview with the whole default budget."""
    plan = await summary.run_sections(input, ports, runtime)
    if plan.outcome is not None:
        return [plan.outcome]
    for index in range(plan.chunks if complete else 0):
        await summary.run_chunk(ChunkInput(input, plan, index), ports, runtime)
    budget = runtime.settings["summary_budget_s"]
    overview = OverviewInput(input, plan, complete, budget)
    return [await summary.run_overview(overview, ports, runtime)]


# --- the method's entry points on synthetic documents (#371) ---------------------------------

LINES = {
    "en": "Line {n} reports that pump {n} pressure changed by {n} percent during the run.",
    "zh": "第 {n} 項 製程 參數 變更 須經 驗證 與 簽核 後 方可 生效 。",  # spaced: the fake's words
}
PARAGRAPH_LINES = 8


def paragraphs(chars: int, lang: str, numbers: Iterator[int]) -> list[str]:
    """Paragraphs of PARAGRAPH_LINES distinct lines in lang, together about chars characters."""
    lines: list[str] = []
    total = 0  # characters with a separator each
    while total < chars:
        lines.append(LINES[lang].format(n=next(numbers)))
        total += len(lines[-1]) + 1
    runs = range(0, len(lines), PARAGRAPH_LINES)
    return [" ".join(lines[i : i + PARAGRAPH_LINES]) for i in runs]


def assembly(sections: list[tuple[str, list[str]]]) -> bytes:
    """The assembly input sections() reads: per section its heading ("" for none) and its
    paragraphs."""
    document = DoclingDocument(name="synthetic")
    for heading, body in sections:
        if heading:
            document.add_heading(heading)
        for text in body:
            document.add_text(label=DocItemLabel.TEXT, text=text)
    return json.dumps({"document": document.export_to_dict()}).encode()


def outlined(sections: list[tuple[int, str, int]], lang: str = "en") -> bytes:
    """An assembly of sections (level, heading, characters): the heading a title item at level 0,
    else a section header at its level (docling's SectionHeaderItem.level, as the Markdown
    stage gives it), then paragraphs of about the given characters (none for 0)."""
    numbers = itertools.count(1)
    document = DoclingDocument(name="synthetic")
    for level, heading, chars in sections:
        if level:
            document.add_heading(heading, level=level)
        else:
            document.add_title(heading)
        for text in paragraphs(chars, lang, numbers) if chars else []:
            document.add_text(label=DocItemLabel.TEXT, text=text)
    return json.dumps({"document": document.export_to_dict()}).encode()


def shaped(total_bytes: int, section_chars: int | None, lang: str) -> bytes:
    """An assembly of about total_bytes UTF-8 bytes of text in lang: sections of section_chars
    characters under numbered headings, or one section without a heading (None)."""
    numbers = itertools.count(1)
    if section_chars is None:
        per_char = len(LINES[lang].encode()) / len(LINES[lang])
        return assembly([("", paragraphs(round(total_bytes / per_char), lang, numbers))])
    sections, size = [], 0
    while size < total_bytes:
        body = paragraphs(section_chars, lang, numbers)
        sections.append((f"{len(sections) + 1} Heading {len(sections) + 1}", body))
        size += sum(len(p.encode()) for p in body)
    return assembly(sections)


ITEM = DocumentItem(item_id="document-summary:#", method="document-summary", target_ref="#",
                    document_uid="doc_1", input_refs=[])  # fmt: skip


def citing_every_statement(request: dict[str, Any]) -> dict:
    """The fake, except that each reduce sentence cites every statement it is given."""
    body = answer(request)
    if step(request) == "reduce":
        count = len(statements(prompt(request)))
        for sentence in body["sentences"]:
            sentence["sources"] = list(range(1, count + 1))
    return body


def repairing_every(answers: Callable[[dict[str, Any]], dict] = answer):
    """answers, except that each sentence fails its first verify and passes the next: every
    sentence is repaired once and its rewrite (the same text) verified, as planned() assumes."""
    verdicts: Counter[str] = Counter()

    def judge(sentence: str) -> bool:
        verdicts[sentence] += 1
        return verdicts[sentence] % 2 == 0

    def reply_to(request: dict[str, Any]) -> dict:
        return answer(request, judge) if step(request) == "verify" else answers(request)

    return reply_to


def asking(sent: list[dict[str, Any]], answers: Callable[[dict[str, Any]], dict] = answer):
    """The method's ask over the fake: each request is appended to sent, its answer parsed."""

    async def ask(step: str, request: dict[str, Any], parse: Callable[[str], Any]) -> Any:
        sent.append(request)
        return parse(json.dumps(answers(request)))

    return ask


async def run_method(inputs: bytes, ask) -> tuple[dict[str, Any], MethodOutput, dict[str, Any]]:
    """The sections document, the output and the record of the three entry points, the sections
    document and each chunk's excerpt read back from JSON as the stage stores them."""
    document = json.loads(json.dumps(document_summary.sections(ITEM, [inputs])))
    chunks = [
        await document_summary.chunk(
            json.loads(json.dumps(document_summary.excerpt(document, i))), ask
        )
        for i in range(len(document["chunks"]))
    ]
    output, record = await document_summary.overview(document, chunks, ask)
    return document, output, record


# --- request times on a virtual clock (#396) -------------------------------------------------


class VirtualLoop(asyncio.SelectorEventLoop):
    """An event loop whose clock jumps to the next timer when nothing is ready: a sleep takes no
    wall time, so request times measured on it are exact."""

    def __init__(self) -> None:
        super().__init__()
        self.now = 0.0

    def time(self) -> float:
        return self.now

    def _run_once(self) -> None:
        if not self._ready and self._scheduled:  # type: ignore[attr-defined]
            self.now = max(self.now, self._scheduled[0]._when)  # type: ignore[attr-defined]
        super()._run_once()  # type: ignore[misc]


async def timed(
    document: dict[str, Any], answers: Callable[[dict[str, Any]], dict], slots: int, at_once: int
) -> tuple[float, float, Counter[str], Counter[str]]:
    """On a VirtualLoop: every chunk of document, at_once at a time (summarize.py's gate), then
    the overview with at_once requests in flight (run_overview's gate), each request holding one
    of slots (a worker's summary_requests_per_worker, cli.py's Bounded) for one time unit. (The
    chunks' time, the overview's, the chunks' requests by step, the overview's.)"""
    loop = asyncio.get_running_loop()
    gate, chunk_gate, overview_gate = (asyncio.Semaphore(n) for n in (slots, at_once, at_once))
    steps: Counter[str] = Counter()

    async def ask(_: str, request: dict[str, Any], parse: Callable[[str], Any]) -> Any:
        steps[step(request)] += 1
        async with gate:
            await asyncio.sleep(1)
        return parse(json.dumps(answers(request)))

    async def one(i: int) -> dict[str, Any]:
        async with chunk_gate:
            excerpt = json.loads(json.dumps(document_summary.excerpt(document, i)))
            return await document_summary.chunk(excerpt, ask)

    async def overview_ask(name: str, request: dict[str, Any], parse: Callable[[str], Any]) -> Any:
        async with overview_gate:
            return await ask(name, request, parse)

    start = loop.time()
    results = await asyncio.gather(*(one(i) for i in range(len(document["chunks"]))))
    chunks_time, chunk_steps = loop.time() - start, Counter(steps)
    steps.clear()
    start = loop.time()
    output, _ = await document_summary.overview(document, list(results), overview_ask)
    assert output.outcome == "success", output
    return chunks_time, loop.time() - start, chunk_steps, steps
