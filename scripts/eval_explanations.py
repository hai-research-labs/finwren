"""Ask several models for explanations from the same passages, to be graded without names.

    $env:FINSIGHT_HELP_API_KEY = "..."        # OpenRouter; never write it into a file here
    uv run python scripts/eval_explanations.py --run-name explain
    uv run python scripts/eval_explanations.py --run-name explain --score

Needs Ollama with the two small models, and the search index of the development reports
(data/library/breakdown, made by scripts/eval_breakdown.py). The large model answers through
OpenRouter. The passages are searched once for all models. A run that stopped goes on where it
was when it is started again with the same name.

Writes to data/eval/<run>/: answers.jsonl, sheet.md (the answers without the names of the models)
and key.json (the names; not to be opened before grading). --score reads grades.tsv there.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

import httpx

from finsight.api import build_retriever
from finsight.config import Settings, get_settings
from finsight.evals.explanations import (
    Explanation,
    Written,
    grading_sheet,
    load,
    read_grades,
    scores,
    with_the_answer,
)
from finsight.help.routes import build_help_llm
from finsight.llm import LLM, DecodingParams, OllamaLLM
from finsight.paths import DATA_DIR, PROJECT_ROOT
from finsight.prompts import IN_WORDS_PROMPT, SHOW_WORK_PROMPT, Message, build_user_prompt
from finsight.schemas import Filters

QUESTIONS = PROJECT_ROOT / "docs" / "explanation-questions.tsv"
INDEX_DIR = DATA_DIR / "library" / "breakdown"
PROMPTS = {"site prompt": SHOW_WORK_PROMPT, "text prompt": IN_WORDS_PROMPT}


def build_writers(settings: Settings, finetuned: str, original: str) -> dict[str, tuple[LLM, str]]:
    """Name -> model and prompt. The fine-tuned model also answers with the prompt of the site,
    which shows how much of a difference the prompt alone makes."""

    def local(model: str) -> LLM:
        timeout, n_ctx = settings.request_timeout_s, settings.n_ctx
        return OllamaLLM(settings.ollama_url, model, timeout, n_ctx, prompt_format="gemma4")

    large = build_help_llm(settings)
    if large is None:
        sys.exit("Set FINSIGHT_HELP_API_KEY to the OpenRouter key.")
    tuned = local(finetuned)
    return {
        "fine-tuned, site prompt": (tuned, "site prompt"),
        "fine-tuned, text prompt": (tuned, "text prompt"),
        "original, text prompt": (local(original), "text prompt"),
        "large, text prompt": (large, "text prompt"),
    }


def find_passages(settings: Settings, asked: list[Explanation]) -> dict[str, dict[str, Any]]:
    """What every model is given: the passages of the search, with the right one among them."""
    settings = settings.model_copy(update={"library_dir": INDEX_DIR, "qdrant_url": ""})
    retriever = build_retriever(settings)
    index = getattr(retriever, "index", None)
    if index is None:
        sys.exit(f"No search index in {INDEX_DIR}: run scripts/eval_breakdown.py first.")
    texts = {c.id: c.text for c in index.chunks}
    given = {}
    for q in asked:
        found = [p.text for p in retriever.retrieve(q.question, Filters(ticker=q.ticker))]
        passages, place = with_the_answer(found, texts[q.passage], settings.retrieval_k)
        given[q.question] = {"passages": passages, "place": place}
    return given


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-name", required=True)
    parser.add_argument("--part", choices=["first", "second"], help="only these questions")
    parser.add_argument("--limit", type=int, default=None, help="only the first N questions")
    parser.add_argument("--finetuned", default="finsight-e2b-sw-r16", help="its name in Ollama")
    parser.add_argument("--original", default="gemma4:e2b", help="its name in Ollama")
    parser.add_argument("--score", action="store_true", help="count the grades in grades.tsv")
    args = parser.parse_args()
    asked = load(QUESTIONS.read_text("utf-8"))
    asked = [q for q in asked if args.part in (None, q.part)][: args.limit]
    out_dir = DATA_DIR / "eval" / args.run_name
    if args.score:
        key = json.loads((out_dir / "key.json").read_text("utf-8"))
        grades = read_grades((out_dir / "grades.tsv").read_text("utf-8"), key)
        print("\n".join(scores(asked, grades, key)))
        return

    settings = get_settings()
    writers = build_writers(settings, args.finetuned, args.original)
    out_dir.mkdir(parents=True, exist_ok=True)
    passages_file, answers_file = out_dir / "passages.json", out_dir / "answers.jsonl"
    given = json.loads(passages_file.read_text("utf-8")) if passages_file.exists() else {}
    if missing := [q for q in asked if q.question not in given]:
        print("searching the passages ...")
        given |= find_passages(settings, missing)
        passages_file.write_text(json.dumps(given, ensure_ascii=False), "utf-8")
    places = [given[q.question]["place"] for q in asked]
    print(
        f"the search itself finds the right passage for {len(places) - places.count(None)}", end=""
    )
    print(f" of {len(asked)} questions")

    rows: list[dict[str, Any]] = []
    if answers_file.exists():
        lines = answers_file.read_text("utf-8").splitlines()
        rows = [json.loads(line) for line in lines if line.strip()]
    done = {(r["question"], r["writer"]) for r in rows}
    params = DecodingParams(max_new_tokens=400)
    with answers_file.open("a", encoding="utf-8") as f:
        for writer, (llm, prompt) in writers.items():  # one model at a time: it stays loaded
            print(f"{writer} ({llm.name})")
            for n, q in enumerate(asked, 1):
                if (q.question, writer) in done:
                    continue
                messages: list[Message] = [
                    {"role": "system", "content": PROMPTS[prompt]},
                    {
                        "role": "user",
                        "content": build_user_prompt(q.question, given[q.question]["passages"]),
                    },
                ]
                started = time.perf_counter()
                try:
                    made = llm.generate(messages, params)
                except (httpx.HTTPError, RuntimeError) as e:
                    sys.exit(f"{llm.name} did not answer: {e}\nStart again to go on from here.")
                rows.append(
                    {
                        "question": q.question,
                        "writer": writer,
                        "text": made.text,
                        "model": made.model,
                        "seconds": round(time.perf_counter() - started, 2),
                        "tokens": [made.prompt_tokens, made.completion_tokens],
                        "cost_usd": made.cost_usd,
                    }
                )
                f.write(json.dumps(rows[-1], ensure_ascii=False) + "\n")
                f.flush()
                print(f"  {n}/{len(asked)}  {rows[-1]['seconds']:.1f} s", flush=True)

    wanted = {q.question for q in asked}
    written = [Written(r["question"], r["writer"], r["text"]) for r in rows]
    sheet, key = grading_sheet(
        asked,
        [w for w in written if w.question in wanted],
        {question: g["passages"] for question, g in given.items()},
    )
    (out_dir / "sheet.md").write_text(sheet, "utf-8")
    (out_dir / "key.json").write_text(json.dumps(key, indent=1), "utf-8")
    cost = sum(r["cost_usd"] or 0.0 for r in rows)
    print(f"{len(key)} answers saved in {out_dir}; charged {cost:.4f} USD. Done.")


if __name__ == "__main__":
    main()
