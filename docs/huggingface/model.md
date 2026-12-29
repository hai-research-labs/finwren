---
license: apache-2.0
license_link: https://ai.google.dev/gemma/docs/gemma_4_license
base_model: google/gemma-4-E2B-it
base_model_relation: finetune
pipeline_tag: text-generation
language: [en]
library_name: gguf
tags: [finance, sec, 10-k, question-answering, rag, lora, llama.cpp]
---

# finWren: Gemma 4 E2B for questions about SEC 10-K reports

A fine-tuned [Gemma 4 E2B](https://huggingface.co/google/gemma-4-E2B-it) that answers questions
about numbers in US annual reports (10-K). It reads passages from a report, copies each figure
with the number of its source, and writes the formula instead of doing the arithmetic. It
declines when the figure is not in the passages.

It is the model behind [finWren](https://finwren.yogasuhas.com), where it runs on a server with
2 CPU cores and no GPU.

| | |
|---|---|
| File | `finsight-e2b-sw-r16-Q4_K_M.gguf` (3.4 GB, 4-bit, for llama.cpp and Ollama) |
| Code | [hai-research-labs/finwren](https://github.com/hai-research-labs/finwren) |
| Answers to every test question, training log | [finwren-experiments](https://huggingface.co/datasets/yogasuhas/finwren-experiments) |

The project was called finsight-llm until December 2026, so the file keeps that name.

## Results

Test: 623 questions on 40 companies that are not in the training data. The right answers come from
the figures that the companies filed with the SEC (XBRL), and the right passages are given to the
model. All models get the same prompt, and code calculates the formula that they write.

| Model | Right, of 530 | One figure, of 208 | One calculation, of 239 | Several steps, of 83 | Number invented, of 93 |
|---|---|---|---|---|---|
| **This model** | **429 (81%)** | 173 | 195 | 61 | **13** |
| Gemma 4 E2B, not fine-tuned, same build | 308 (58%) | 168 | 93 | 47 | 70 |
| Gemma 4 E2B, not fine-tuned, from Ollama | 365 (69%) | 164 | 153 | 48 | 77 |
| Gemma 4 E4B, twice the size, from Ollama | 432 (82%) | 186 | 184 | 62 | 39 |

- The last column counts the 93 questions whose passages do not hold the answer: the model should
  decline.
- The gain over both untrained versions is significant (McNemar's exact test, p = 2×10⁻¹⁹ and
  p = 8×10⁻⁸). No significant difference from Gemma 4 E4B was found (p = 0.85), which does not
  prove that the two are equal.
- With the search of finWren in front, 19 of 51 number questions of
  [FinanceBench](https://huggingface.co/datasets/PatronusAI/financebench) are right, and 33 of 51
  with the right page given.
- These questions also helped to choose the base model and the answer format, so they are not an
  untouched test.

## How to use it

Start a [llama.cpp](https://github.com/ggml-org/llama.cpp) server:

```bash
llama-server --hf-repo yogasuhas/finsight-gemma4-e2b-sw-GGUF \
  --hf-file finsight-e2b-sw-r16-Q4_K_M.gguf --ctx-size 8192 --port 8080
```

The model was trained on one prompt. Use it as written here, also the line breaks:

```python
import json
from urllib.request import Request, urlopen

SYSTEM = """You are a financial analyst assistant. Answer the question using only the numbered sources, which are excerpts from SEC 10-K filings.
If the answer is a figure stated in a source, give it exactly as written and end with the source you used, like [Source 2].
If the answer needs a calculation, do not do the arithmetic yourself. Write:
Inputs:
A = <line item, fiscal year>: <figure exactly as written in the source> [Source n]
B = <line item, fiscal year>: <figure exactly as written in the source> [Source n]
Formula: <expression using A, B, ... with + - * / and brackets>
Answer: <your estimate> [Source n]
A calculator recomputes the answer from your formula. Multiply by 100 for a percentage. If the inputs use different units, convert in the formula (for example A * 1000).
Every figure, and every input, must be the exact line item and fiscal year the question asks for. Never substitute a different line item or year. If any of them is not in the sources, reply exactly: Insufficient verified data in the provided sources."""

passages = [
    "Consolidated Statements of Operations (in millions)\n"
    "2025 | 2024 | 2023\n"
    "Total revenue | $ 1,250 | $ 1,100 | $ 980\n"
    "Operating income | 300 | 242 | 196"
]
question = "What was the operating margin in fiscal 2025, as a percentage?"

sources = "\n\n".join(f"[Source {i}]\n{p}" for i, p in enumerate(passages, start=1))
prompt = (
    f"<|turn>system\n{SYSTEM}<turn|>\n"
    f"<|turn>user\nSOURCES:\n{sources}\n\nQUESTION: {question}<turn|>\n"
    "<|turn>model\n"
)
body = {
    "prompt": prompt,
    "n_predict": 256,
    "temperature": 0,
    "repeat_penalty": 1.1,
    "stop": ["<turn|>"],
}
request = Request(
    "http://localhost:8080/completion",
    json.dumps(body).encode(),
    {"Content-Type": "application/json"},
)
print(json.load(urlopen(request))["content"])
```

This prints the answer below. **Calculate the result from the formula yourself.** The number after
`Answer:` is only the model's estimate. In the test above, code had to correct it
in 123 of 283 calculations.

```
Inputs:
A = Operating income, fiscal year 2025: $300 million [Source 1]
B = Total revenue, fiscal year 2025: $1,250 million [Source 1]
Formula: A / B * 100
Answer: 24% [Source 1]
```

## Training

- **Data:** 1,375 examples from the 10-K reports of 51 companies: 1,017 answers and 358 questions
  that must be declined. The right figures come from the companies' SEC data. An example was kept
  only when its inputs stand in the passages that it cites and its formula gives the filed value.
  Six more companies were used for validation.
- **No overlap:** no company of the 623 test questions or of FinanceBench is in the training data.
- **Method:** LoRA (rank 16) on the 4-bit base, 2 epochs, learning rate 2×10⁻⁴, at most 3,328
  tokens per example (1,365 of the 1,375 fitted), 2 h 14 min on one 8 GB laptop GPU (RTX 2080).
- **Export:** merged into the 16-bit base model and quantized to Q4_K_M with llama.cpp.

The settings are in
[train_gemma4.yaml](https://github.com/hai-research-labs/finwren/blob/main/training/configs/train_gemma4.yaml).

## Limits

- Check every figure against the source. In the test above, the model gave a wrong answer to 75 of
  530 questions, mostly the wrong year or line item.
- It writes dollars also where the report counts something else, such as customers, days or tons.
  finWren compares the unit with the row and heading of the table afterwards; the model alone
  does not ([#128](https://github.com/hai-research-labs/finwren/issues/128)).
- It takes the wrong year more often when a passage shows a table without the years above it.
- It was trained on questions about numbers. It often declines questions about text, such as risks
  or strategy.
- Passages that hold only a part of the needed figures were in neither the training nor the test.
- Only English 10-K reports of US companies were tested.
- It is not investment advice.

## Licence

Apache 2.0, as the base model Gemma 4 E2B by Google. Changes: fine-tuned with LoRA as described
above, merged, and quantized to 4 bits.
