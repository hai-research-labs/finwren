# Run, measure and train

## With Docker (the released image, model and index included)

```bash
cd deploy/hai-lab
export FINSIGHT_IMAGE=ghcr.io/hai-research-labs/finsight-llm:live
docker compose -f compose.yml -f compose.ci.yml up -d llama qdrant finsight
# first start downloads the 3 GB model; then open http://localhost:7860
```

Optional settings go in `deploy/hai-lab/finsight.env`:
- `FINSIGHT_SEC_EDGAR_USER_AGENT="Your Name you@example.com"` turns on the XBRL answers,
  the XBRL check and adding companies by ticker. The SEC requires a contact address.
- `FINSIGHT_HELP_API_KEY` (OpenRouter) turns on the written answers of the help chat. Without it the
  chat shows the matching sections of the pages.
- `FINSIGHT_ADMIN_PASSWORD` (12 characters or more) turns on `/admin`: the questions to the help chat,
  their cost and a switch. `FINSIGHT_ADMIN_HELP_API_KEY` gives its own chat a separate key.
- `FINSIGHT_OTEL_ENDPOINT` sends traces.

## From source

Requirements: [uv](https://docs.astral.sh/uv/), Docker (for the model server), Python 3.12.

```bash
uv sync
# the fine-tuned model, served by llama.cpp as in production
docker run -d -p 8080:8080 ghcr.io/ggml-org/llama.cpp:server-b13597 \
  --hf-repo yogasuhas/finsight-gemma4-e2b-sw-GGUF --hf-file finsight-e2b-sw-r16-Q4_K_M.gguf \
  --alias finsight-e2b-sw-r16-Q4_K_M --host 0.0.0.0 --port 8080 --ctx-size 8192 \
  --batch-size 2048 --ubatch-size 2048 --flash-attn on
export SEC_EDGAR_USER_AGENT="Your Name you@example.com" FINSIGHT_SEC_EDGAR_USER_AGENT="$SEC_EDGAR_USER_AGENT"
uv run python scripts/download_data.py                  # FinanceBench and training data
uv run python scripts/build_library.py --financebench   # download 10-Ks, build the index
export FINSIGHT_BACKEND=llamaserver FINSIGHT_LLAMA_SERVER_MODEL=finsight-e2b-sw-r16-Q4_K_M \
       FINSIGHT_PROMPT_FORMAT=gemma4 FINSIGHT_ANSWER_FORMAT=show_work
uv run uvicorn finsight.api:create_app --factory --port 7860
```

Checks run before every commit and in CI: `uv run ruff check`, `uv run ruff format --check`,
`uv run mypy src scripts tests`, `uv run pytest`. CI also uses the pages in a browser:
`uv run --group browser pytest tests/browser`. [docs/testing.md](testing.md) lists the tests of every feature.

## From an AI assistant

The [README](../README.md#use-it-from-your-ai-assistant) connects an assistant to the public server. To run the tools
on your own computer, with your own model and reports, follow the local (stdio) setup on the
[MCP Integration](https://finwren.yogasuhas.com/integrations) page.

## Reproduce the measurements

```bash
uv run python scripts/build_heldout.py                       # held-out test set (40 companies)
uv run python scripts/eval_heldout.py --run-name heldout-sft # with the model settings above
uv run python scripts/eval_search.py --download              # search test data (42 companies)
uv run python scripts/eval_search.py --run-name search       # search ablations, no model
export FINSIGHT_QDRANT_URL=data/library/qdrant               # search with Qdrant, as on the site
uv run python scripts/evaluate.py --mode rag --xbrl-check --run-name rag   # FinanceBench end to end
uv run python scripts/compare_runs.py <run-a> <run-b>        # paired comparison, McNemar's test
uv run --group judge python scripts/eval_judge.py <run>      # descriptive answers, local judge (Ragas)
```

The experiments behind these numbers, also the failed ones, are listed in [docs/experiments.toml](experiments.toml).
Their answers, settings and training logs are [published](https://huggingface.co/datasets/yogasuhas/finwren-experiments);
`scripts/build_experiments.py` collects them.

The judge runs on a local Ollama server (default `qwen2.5:7b`); nothing is sent to a paid service.

## Train the model

Training is a separate uv project (`training/`, CUDA, unsloth), so GPU packages never enter the
serving environment.

```bash
uv run python scripts/build_sft_corpus.py             # training corpus: 10-Ks and XBRL of 51 companies
uv run python scripts/build_sft_show_work.py          # 1,375 show-your-work examples, each checked by the calculator
uv run --project training python training/train_gemma4.py --check-template   # train/serve prompt parity
uv run --project training python training/train_gemma4.py                    # LoRA r=16, 2 epochs
uv run --project training python training/export_gemma4.py                   # merge, then GGUF Q4_K_M
```

- Rows longer than the sequence limit are dropped, so 1,365 examples are trained on.
- Validation uses six companies held out whole.
- No held-out test company or FinanceBench company is used.
