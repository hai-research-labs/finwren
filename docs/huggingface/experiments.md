---
license: mit
pretty_name: finWren experiments
language: [en]
size_categories: [1K<n<10K]
task_categories: [question-answering]
tags: [finance, sec, 10-k, evaluation, fine-tuning]
configs:
  - config_name: heldout_fine_tuned
    data_files: runs/e2b-sft-q4-sw-heldout/predictions.jsonl
  - config_name: heldout_before
    data_files: runs/gemma4-e2b-sw-heldout/predictions.jsonl
  - config_name: loss_curve
    data_files: training/e2b-sw-r16/loss.csv
---

# finWren experiments

The tests behind [finWren](https://finwren.yogasuhas.com), a service that answers questions
about SEC 10-K reports with a small fine-tuned model: what was tried, what failed, what was
kept, and the answer to every question. The code is at
<https://github.com/hai-research-labs/finwren>, and the model is
[finsight-gemma4-e2b-sw-GGUF](https://huggingface.co/yogasuhas/finsight-gemma4-e2b-sw-GGUF).

## Main result

623 questions on 40 companies that are not in the training data, with the right passages given:

| Model | Right, of 530 | Number invented, of 93 | Run |
|---|---|---|---|
| **Gemma 4 E2B, fine-tuned** | **429 (81%)** | **13** | `e2b-sft-q4-sw-heldout` |
| Gemma 4 E2B, same build, not fine-tuned | 308 (58%) | 70 | `e2b-base-q4-sw-heldout` |
| Gemma 4 E2B from Ollama, not fine-tuned | 365 (69%) | 77 | `gemma4-e2b-sw-heldout` |
| Gemma 4 E4B from Ollama, twice the size | 432 (82%) | 39 | `gemma4-e4b-sw-heldout` |

Eleven experiments are included, also the ones that failed: four fine-tunes of Llama 3.2 3B, a
reranker, and shorter passages.

## Files

- `experiments.json`: for each experiment the question, the result, the decision and the
  counts. The counts are computed from the answers in `runs/`.
- `runs/<run>/`: one row for each question, and `summary.json` with the settings.
- `training/<run>/`: settings, log and `loss.csv` of each fine-tune.
- `manifest.json`: size and SHA-256 of every file here, and of the training and test files
  that are not here.

## Tests

- **heldout:** 623 questions on 40 companies that are not in the training data. The right
  answers come from the companies' SEC filings (XBRL). For 93 of the questions the passages
  do not hold the answer, and the model should decline.
- **financebench:** 112 questions on 10-K reports from
  [FinanceBench](https://huggingface.co/datasets/PatronusAI/financebench). `oracle` runs get
  the right pages, `rag` runs use our search. FinanceBench has its own licence, so only its
  question ids are given here, with our answers and scores.
- **pages:** is the page with the answer among the first four passages?
- **search:** do the first four passages show every number that the answer needs?
- **wording:** 87 facts, each asked in six ways.

The first FinanceBench runs (`base-llama32-3b`, `rag-base-v1`, `ft-v1` to `ft-v3`) are scored in
an older way: every question with a number in its reference counts, also yes/no questions.
Compare them only with each other.

## What was not recorded

- GPU memory, console output and the version of the code at the time of each run.
- The checksums of the models that Ollama downloaded. `summary.json` gives their names.
- Checksums during training. Those in `manifest.json` were taken afterwards. Two logs show
  fewer rows than the files. For `e2b-sw-r16`, training left out examples longer than 3,328
  tokens (1,365 of 1,375 were used), and validation used a sample of 80, of which 73 fitted.
  For `qlora-r16-v1`, validation used a sample of 200 of 763.

## Use

The held-out questions are public from now on. A model trained after December 2026 may have
seen them.
