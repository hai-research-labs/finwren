"""Ask the help chat the questions of docs/help-questions.tsv with the real model.

    $env:FINSIGHT_HELP_API_KEY = "..."        # OpenRouter; never write it into a file here
    uv run python scripts/eval_help.py --run-name help-haiku
    uv run python scripts/eval_help.py --run-name help-other --model some/model

Prints the replies that look wrong and what the run cost, and writes every reply with the
sections it was given to data/eval/<run>/answers.md, to be read by a person.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor

from finsight.brand import site_pages
from finsight.config import Settings, get_settings
from finsight.evals.help_chat import HelpQuestion, load, problem, summary
from finsight.help.bot import MAX_CALLS, HelpBot, Reply
from finsight.help.routes import build_help_llm
from finsight.help.sections import HelpIndex, load_sections
from finsight.llm import LLM, DecodingParams, Generation
from finsight.paths import DATA_DIR, PROJECT_ROOT
from finsight.prompts import Message

# As in the library of the site, for the questions about a company.
COMPANIES = {"AAPL": "Apple Inc.", "NKE": "NIKE, Inc.", "MSFT": "MICROSOFT CORP"}


class Recorder:
    """The model, with what it was given and wrote, also when the reply does not show it."""

    def __init__(self, llm: LLM) -> None:
        self._llm = llm
        self.name = llm.name
        self.prompt = ""
        self.generation: Generation | None = None

    def generate(self, messages: Sequence[Message], params: DecodingParams) -> Generation:
        self.prompt = messages[-1]["content"]
        self.generation = self._llm.generate(messages, params)
        return self.generation


def ask(
    settings: Settings, llm: LLM, index: HelpIndex, asked: HelpQuestion
) -> tuple[Reply, Recorder]:
    """A follow-up comes after the real answer to the question before it."""
    seen = Recorder(llm)
    bot = HelpBot(
        settings.help_name,
        settings.product_name,
        index,
        seen,
        DecodingParams(max_new_tokens=settings.help_max_tokens),
        lambda: COMPANIES,
    )
    last = bot.reply(asked.previous[-1]).text if asked.previous else ""
    seen.prompt, seen.generation = "", None
    return bot.reply(asked.question, asked.previous, last), seen


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-name", required=True)
    parser.add_argument("--model", help="instead of the models of the settings")
    parser.add_argument("--limit", type=int, default=None, help="only the first N questions")
    args = parser.parse_args()
    settings = get_settings()
    if args.model:
        settings = settings.model_copy(update={"help_models": args.model})
    llm = build_help_llm(settings)
    if llm is None:
        sys.exit("Set FINSIGHT_HELP_API_KEY to the OpenRouter key.")
    pages = {p: t for p, t in site_pages(settings).items() if "</html>" in t}
    index = HelpIndex(load_sections(settings, pages))
    text = (PROJECT_ROOT / "docs" / "help-questions.tsv").read_text("utf-8")
    questions = load(text)[: args.limit]
    print(f"{len(questions)} questions to {llm.name}")
    with ThreadPoolExecutor(MAX_CALLS) as pool:
        replies = list(pool.map(lambda q: ask(settings, llm, index, q), questions))

    rows, report, cost = [], [], 0.0
    out_dir = DATA_DIR / "eval" / args.run_name
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "predictions.jsonl").open("w", encoding="utf-8") as f:
        for asked, (reply, seen) in zip(questions, replies, strict=True):
            wrong = problem(asked, reply)
            rows.append((asked, wrong))
            made = seen.generation
            cost += (made.cost_usd or 0.0) if made else 0.0
            record = {
                "group": asked.group,
                "question": asked.question,
                "previous": asked.previous,
                "kind": reply.kind,
                "reason": reply.reason,
                "answer": reply.text,
                "links": [link.url for link in reply.links],
                "written": made.text if made else None,
                "model": made.model if made else None,
                "tokens": [made.prompt_tokens, made.completion_tokens] if made else None,
                "problem": wrong,
            }
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
            before = f" (after: {' | '.join(asked.previous)})" if asked.previous else ""
            report.append(
                f"## {asked.question}{before}\n\n{reply.kind} {reply.reason or ''}\n{wrong}\n\n"
                f"**Shown:** {reply.text}\n\n**Written:** {made.text if made else '-'}\n\n"
                f"<details><summary>What the model was given</summary>\n\n"
                f"{seen.prompt}\n\n</details>\n"
            )
            if wrong:
                print(f"- {asked.question}: {wrong}")
    (out_dir / "answers.md").write_text("\n".join(report), "utf-8")
    print("\n".join(summary(rows)))
    print(f"charged for the answers: {cost:.4f} USD; saved in {out_dir}")
    if all(seen.generation is None for _, seen in replies):
        sys.exit("The model gave no answer at all. Is the key right, and does it have credit?")


if __name__ == "__main__":
    main()
