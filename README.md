<h1>
  <img src="docs/brand/banner.png" alt="FinWren: answers from SEC filings you can verify" width="640">
</h1>

**Ask a question about a US company's annual report. Get an answer that you can check.**

Language models can state a wrong financial figure with full confidence. FinWren shows a figure only
after code has found it in the company's report or in the data that the company filed with the SEC.
It recomputes every calculation, links the source, and says so when it is not sure.

**[Try it live](https://finwren.yogasuhas.com)** &nbsp;·&nbsp;
[Connect your AI assistant](#use-it-from-your-ai-assistant) &nbsp;·&nbsp;
[How it works](https://finwren.yogasuhas.com/design) &nbsp;·&nbsp;
[Results](#results) &nbsp;·&nbsp;
[Run it yourself](#run-it)

[![CI](https://github.com/hai-research-labs/finwren/actions/workflows/ci.yml/badge.svg)](https://github.com/hai-research-labs/finwren/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/hai-research-labs/finwren)](https://github.com/hai-research-labs/finwren/releases)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue)](LICENSE)

![A yes/no question on Nike's gross margin is answered with the calculation and the label SEC verified; a question on Boeing's backlog with the passage of the report](docs/brand/demo.gif)

## Three ways to an answer

The language model is the last resort, not the first. Each question takes the most certain way that fits it.

| Question | Answered from | Language model | Time |
|---|---|---|---|
| "Did Nike's gross margin improve in 2023?" | the figures that the company filed with the SEC, with the formula | not used | under 1 s |
| "Boeing unobligated backlog 2022" | one cell of a table in the report, read by code | not used | under 1 s |
| "Why did Nike's gross margin decrease in fiscal 2023?" | passages found in the report | Gemma 4 E2B, fine-tuned for this task | about 20 to 30 s |

Before an answer of the model is shown, code checks that every figure stands in a passage of the report,
recomputes the calculation, and compares standard items with the SEC's data. The answer then carries one of
three labels: **SEC verified**, **Found in the filing, not SEC verified**, or **Withheld** with the reason.

## What makes it different

- **Small and self-hosted.** One server with two CPU cores and no GPU answers the questions about companies,
  without a paid model service. Only the help chat about FinWren itself uses one.
- **A fine-tune with a measured gain.** With the right passages given, 429 of 530 number questions right, 365 before.
  Where the passages lack the answer, it invents a number for 13 of 93 questions, 77 before.
- **Made for AI assistants too.** A public MCP server gives Claude and other assistants the same checked answers.
- **Open about its faults.** The [engineering log](docs/engineering-log.md) gives the cause and the fix of every
  fault found, and the experiments that failed.

## Results

| Test | Result |
|---|---|
| [FinanceBench](https://github.com/patronus-ai/financebench), 51 questions with a number as the answer, as the site answers them | **46 right**, 0 wrong, 5 not answered |
| The same test, all 112 questions on annual reports | **61 right**, 8 partly, 3 wrong, 40 not answered |
| 530 number questions on 40 companies that were not in the training data, right passages given | **429 right** (81%); 365 before fine-tuning |
| The 51 questions when the model answers every one from the search | **20 right** |

The rules for figures and ratios were written after the FinanceBench questions had been read, so those scores are
not independent. [docs/results.md](docs/results.md) has every test and how far each number can be trusted.

## Use it from your AI assistant

```bash
claude mcp add --transport http finwren https://finwren.yogasuhas.com/mcp
```

Then ask, for example: *"Use finwren: how has Boeing's revenue changed since 2018?"* The tools are `ask_10k`,
`search_filings` and `list_library`. Other clients are on the
[MCP Integration](https://finwren.yogasuhas.com/integrations) page.

## Run it

```bash
git clone https://github.com/hai-research-labs/finwren && cd finwren/deploy/hai-lab
export FINSIGHT_IMAGE=ghcr.io/hai-research-labs/finsight-llm:live
docker compose -f compose.yml -f compose.ci.yml up -d llama qdrant finsight
# the first start downloads the 3 GB model; then open http://localhost:7860
```

[docs/running.md](docs/running.md) has the settings, the start from source, and how to repeat the measurements
and the training.

## How it is built

| Component | Choice |
|---|---|
| Model | Gemma 4 E2B, LoRA fine-tune (r=16), GGUF Q4_K_M, served by the llama.cpp server |
| Search | BM25 + bge-small-en-v1.5 (fastembed, ONNX), reciprocal-rank fusion, Qdrant 1.21 |
| App | Python 3.12, FastAPI, uv |
| Interfaces | Chat page, JSON API (`/ask`, `/ask/stream`), MCP (stdio and Streamable HTTP) |
| Hosting | One AWS EC2 m7i-flex.large (2 vCPU, 8 GB), Docker Compose, Caddy (HTTPS) |
| Delivery | GitHub Actions builds and tests one image (GHCR). A merge goes to staging; a version tag goes to the live site. The server pulls each release, checks its health and rolls back by itself. |
| Observability | OpenTelemetry traces of every answer (Arize Phoenix, private), live counts on the Performance page |

<details>
<summary>What happens to a question, step by step</summary>

1. **Finds the passages.** The question's company and fiscal year are detected (tickers,
   names, misspellings) and the company's 10-K is searched: keyword (BM25) search for
   questions about reported numbers, keyword and meaning-based (bge-small) search combined
   for questions about text, in a Qdrant vector database.
2. **Writes the answer.** When a table has a row with the name asked for and a column for the
   year, code reads the cell. In every other case Gemma 4 E2B, fine-tuned with LoRA, answers
   from four passages in a "show your work" format: each figure with its source passage, then a
   formula.
3. **Checks it before it is shown.**
   - Every figure must appear in the passage it cites.
   - A calculator recomputes the formula.
   - Each standard line item (revenue, net income, payables, ...) is compared with the
     value the company reported to the SEC in XBRL for that fiscal year.
   - The result is compared with the filed value of the item and year the question asks for.
   - A label shows the outcome: **SEC verified**, **Found in the filing, not SEC verified**, or
     **Withheld** with the reason. When the passages do not hold a standard figure, the filed
     value is given instead, named as SEC data. Requests for investment advice and attempts to change the
     instructions are refused.
4. **Answers standard figures and ratios from filed data.** A question about one or several years of a
   standard item, or for a ratio, growth rate or average of standard items, is answered from the SEC's XBRL company
   facts, without the model. The page shows the inputs, the formula and a link to each 10-K. A
   definition in the question ("DPO is defined as ...") is followed as written. A yes/no question about such figures
   ("Is its gross margin improving?") is answered with yes or no first.

</details>

<details>
<summary>What is in which folder</summary>

The project was called finsight-llm until December 2026. The Python package, the `FINSIGHT_` settings, the container
image and the published model and index keep that name.

| Path | Contents |
|---|---|
| `src/finsight/` | the app: answer pipeline (`service.py`), API and pages (`api.py`, `static/`), MCP (`mcp_server.py`, `mcp_http.py`), settings (`config.py`) |
| `src/finsight/rag/` | search: splitting reports into passages, the index, and which passages a question gets |
| `src/finsight/sec/` | SEC data: downloads, reported totals, multi-year tables, ratios and the figure check |
| `src/finsight/checks/` | checks around an answer: guardrails, recomputed arithmetic, units |
| `src/finsight/ops/` | running the service: limits, metering, storage, traces |
| `src/finsight/evals/` | test sets, scoring and comparisons; not used by the running app |
| `src/finsight/data/` | training data |
| `tests/unit/` | one test file per module, in the same folders |
| `tests/integration/` | the whole app and the release script, with stand-ins for the SEC, the model and Docker |
| `tests/browser/` | the pages, used in a real browser on three screen sizes |
| `scripts/` | data, index, evaluation and release scripts |
| `training/` | fine-tuning and export |
| `deploy/hai-lab/` | Compose file, Caddy configuration and release script of the server |
| `CONTRIBUTING.md` | how to report a fault and propose a change |
| `docs/results.md`, `docs/running.md` | every measurement; how to run, measure and train |
| `docs/product.md` | the customer, the problem with its evidence, and the requirement each feature serves |
| `docs/huggingface/` | the pages of the model and the two datasets on Hugging Face |
| `docs/engineering-log.md` | every problem found, its cause, the fix and the measurement |

</details>

## Limits

- Only US companies' annual reports (10-K) are covered. Quarterly (10-Q) and current (8-K)
  reports are not.
- Questions for a reason or a description are declined more often than questions for a figure,
  because the search finds their passage less often. The figures of such an answer are compared with
  SEC data, and so is the passage a reason was read in. If that passage gives no total, the reason
  can be that of one division of the company.
- About 21 s per answer and one answer at a time on the 2-vCPU server; further questions wait
  in a short queue.
- It reports what filings state. It gives no investment advice.

## Contribute

[CONTRIBUTING.md](CONTRIBUTING.md) explains how to report a wrong answer, set up the project and
propose a change.

## Licence

The code is under the MIT licence. The model weights follow the licence of Gemma 4 (see its model card). SEC filings are public records.
