# Results

What was measured, on which questions, and how far each number can be trusted. The results of each release
are on the [Performance page](https://finwren.yogasuhas.com/performance).

## All results

All test companies are absent from the training data.

| Test | Result |
|---|---|
| **As the site answers** (FinanceBench, a public test set): standard figures and ratios from SEC data, the rest from the model, each answer graded by reading. Measured with the code of pull request 176 | **46 of 51** number questions, **61 of 112** on annual reports (8 partly right, 3 wrong, 40 not answered), 62 of all 150. Many rules were written after these questions had been read, so this is not an independent result |
| The same 51 number questions when the model answers every one from the search: correct | **20** (19 before the search by row names, 21 with the library before 2026-12-29, 24 before the latest search change, 18 with the first search design; 33 with the right page given) |
| Of these: answers shown after every check that are correct | **20 of 27** (74%), with 24 of the 51 questions declined or withheld; 11 of the 27 are labelled SEC verified |
| 530 number questions on 40 companies, right passages given: correct | **429** (81%); before fine-tuning 365 as released, 308 built the same way; Gemma 4 E4B 432 |
| 93 questions whose passages lack the answer: a number invented | **13**; before fine-tuning 77 as released, 70 built the same way; Gemma 4 E4B 39 |
| Multi-step calculations (83 of the 530): correct | **61**; untrained model 13 with a plain prompt, 48 with the show-your-work prompt and calculator |
| Search, 1,431 questions on 42 companies: all numbers of the answer in the 4 passages found | **71.4%** formal, **81.8%** casual wording (first search design 54.9% and 39.8%) |
| 87 facts, each asked in six wordings, end to end: correct of 522 | **364** (326 before the latest search change) |
| 24 new questions for a reason or a description, right passage given: complete answers | **17**; 7 with the instructions before 0.8.0 |
| FinanceBench, 61 descriptive questions: answers shown / supported by the passages (local judge) | **15** now; judged with the library before 2026-12-29: 20 / 0.71, agreement with the reference answer 0.18 |
| Time per answer on the 2-vCPU server | about 21 s |

## How to read them

- The fine-tune's gain is significant against the released model with the same prompt (365, McNemar's
  exact test, p = 8×10⁻⁸) and against an untrained model built the same way (308, p = 2×10⁻¹⁹).
- The 530 and the 93 questions are one test set of 623.
- Between the fine-tune and Gemma 4 E4B, a model twice its size, the test finds no significant
  difference (p = 0.85). That does not prove that they are equal.
- The latest search change helps the wording test and lost three FinanceBench questions
  (p = 0.25). It was kept because the larger search test improved.
- The library of 2026-12-29 keeps the years on every part of a long table. In the A1 development questions
  109 of 196 about management discussion were right with this change, 97 before. On FinanceBench it lost two number
  questions and won none (p = 0.50). The search and wording tests above were not repeated with it.
- The search now also compares the question with the names of the table rows. Of the 196 questions about management
  discussion, 143 are right with this change and 120 before (24 won, 1 lost, p = 2×10⁻⁶). These questions use the
  words of the table. On FinanceBench it won one question.
- Since 0.6.0 code reads the cell when one row and one year fit the question. With it 179 of the 196 are right, and 33
  of 60 questions in everyday words (23 before). Both were worked out from the saved answers of a run with a wider
  version of this reader, not measured again. On FinanceBench it changes nothing, because its questions are long.
- FinanceBench is scored strictly. Four of the seven shown answers scored wrong differ from the
  reference mainly by rounding: $381.6 million against $382 million, $4,625 million against
  $4.60 billion, $0.389 billion against $0.40 billion, and a return on assets of 1.42% against 0.01.
- The first search design was measured on an earlier version of the search test with 1,420 questions.
  The two versions give similar scores: the second design reached 63.4% on 1,420 and 64.4% on 1,431.
- FinanceBench has 10,231 questions, but only 150 are public. The 112 on 10-K reports are used here: 51 have a
  plain number as the answer, 61 need text. The other 38 are on documents that the library does not hold.
- FinanceBench guided some of the fixes, so its scores are development results. The 530 number
  questions were used for no training data, but they also chose the base model and the answer format.
  Questions for which the passages hold only a part of the figures were left out of that test.
- The fine-tune took 2 h 14 min on one 8 GB laptop GPU (RTX 2080).
- How each result was reached, including the approaches that failed, is in
  [docs/engineering-log.md](engineering-log.md).
