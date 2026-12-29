---
license: other
license_name: sec-filings-public-records
pretty_name: finWren 10-K passages
language: [en]
size_categories: [10K<n<100K]
task_categories: [text-retrieval, question-answering]
tags: [finance, sec, 10-k, retrieval, rag, embeddings]
configs:
  - config_name: passages
    data_files: chunks.jsonl
---

# finWren 10-K passages

Annual reports (SEC Form 10-K) of US companies, split into passages, with an embedding for each
passage. [finWren](https://finwren.yogasuhas.com) searches them to answer questions. The code is at
[hai-research-labs/finwren](https://github.com/hai-research-labs/finwren).

This version holds {{passages}} passages from {{reports}} reports of {{companies}} companies, for
fiscal years {{years}}. Most of them are the reports that
[FinanceBench](https://huggingface.co/datasets/PatronusAI/financebench) asks about.

## Files

| File | Content |
|---|---|
| `chunks.jsonl` | one passage per line |
| `embeddings.npy` | one 384-dimensional vector per passage, in the same order, made with [BAAI/bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) |
| `meta.json` | the embedding model and the number of passages |

| Field | Meaning | Example |
|---|---|---|
| `id` | ticker, fiscal year, item and number of the passage | `AAPL-2026-7A-1` |
| `ticker`, `company` | the company | `AAPL`, `Apple Inc.` |
| `fiscal_year` | the fiscal year of the report, as the company names it | `2026` |
| `section` | the item of the report | `Item 7A. Market Risk` |
| `text` | the passage | |

## How it is made

`scripts/build_library.py` downloads the reports from SEC EDGAR, turns them into text and splits
them at paragraphs and table rows into passages of up to about 300 words. The columns of a table
row are separated by `|`. When a table is longer than a passage, each part begins with the title and
the column names of that table.

## Use

```python
import json
import numpy as np
from huggingface_hub import hf_hub_download

repo = "yogasuhas/finsight-10k-index"
with open(hf_hub_download(repo, "chunks.jsonl", repo_type="dataset"), encoding="utf-8") as f:
    passages = [json.loads(line) for line in f]
vectors = np.load(hf_hub_download(repo, "embeddings.npy", repo_type="dataset"))
```

Every new version of the library is a commit here. Give `revision=` to keep one version. The live
service does the same.

## Limits

- The column names of some tables are not recognised, so a later part of such a table can lack them.
- It is a selection for this project, not a sample of all companies.
- The text can differ from the report in layout. Check a figure in the original on
  [SEC EDGAR](https://www.sec.gov/edgar/search/).

## Licence

SEC filings are public records. The splitting code is under the MIT licence.
