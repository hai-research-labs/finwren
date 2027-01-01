## What {{product}} is
{{product}} answers questions about the annual reports (Form 10-K) that US listed companies file with the SEC, the US Securities and Exchange Commission. Each answer shows the figure, the passage of the report it was read from, and a label that says how far it was checked. When the report does not support an answer, {{product}} says so instead of guessing.
Link: /

## Who it is for
It is built for an analyst at a small investment firm who follows 20 to 40 companies and has to trust each number. Students, journalists and anyone else who reads annual reports can use it too. AI assistants and other programs can use it through the Model Context Protocol (MCP).
Link: {{repo_url}}/blob/main/docs/product.md#customer

## What it costs, and whether an account is needed
{{product}} is free to use. There is no account, no sign-in and no installation: open the page and ask. There is no paid plan: no Pro, Premium or Team plan exists, and no accounts.
Link: /

## How to ask a question
Type a question about one company in {{assistant_name}}, the main chat, with the company, the figure and the fiscal year, for example "What was Apple's total net sales in fiscal 2026?". Everyday words and small spelling mistakes are fine. Standard figures such as revenue or net income can cover several years, for example "Walmart's net income from 2018 to 2026". A follow-up such as "and in 2024?" uses the question before it.
Link: /

## What can be asked
Standard figures (revenue, net income, assets, debt, cash flow, dividends), ratios and growth (margins, return on assets, growth between years), yes/no questions about them ("Is its gross margin improving?", "Was it profitable in 2022?"), the figures of a segment, product or region (such as revenue in Greater China), and other figures printed in the report. Questions that ask why something changed ("Why did Nike's gross margin decrease in fiscal 2023?") or for a description, such as risk factors, are answered from the text of the report. They are declined more often than questions for a figure.
Link: /design/how-it-works#flow

## What it cannot do and does not know, such as share prices
It cannot compare companies side by side yet, such as Apple with Microsoft: ask about each one separately. It does not know share prices, market values, news or forecasts. It does not cover quarterly reports (10-Q) or companies that file no 10-K, such as most foreign companies. It does not give investment advice and does not say whether to buy or sell. The search sometimes misses the right passage, and then the question is declined.
Link: /design/how-it-works#limits

## The labels: SEC verified, not SEC verified, withheld
"SEC verified" means that the figure equals what the company itself filed as data with the SEC for the item and year asked. It is given to standard figures of the whole company, such as revenue, net income, total assets and cash flow, and to ratios and growth rates calculated from them. It is also given to figures of a segment, product or region, such as Apple's iPhone revenue, when the company marked the figure as data inside its report; most large companies do so since 2019. "Found in the filing, not SEC verified" means that the figure stands in the passage shown, but was not compared with SEC data, so please check the passage. "Withheld" means that an answer was written but failed a check, so it is not shown.
Link: {{repo_url}}/blob/main/docs/product.md#features

## Why a question was declined or withheld
Usual reasons: the company or the year is not in the list, the report does not give the figure, the search did not find the right passage, the question covers several companies, or a check failed. It helps to name the company, the figure and the fiscal year, to use the words of the report, and to add the missing report. The answer says which reason applies.
Link: /performance#checks-at-work

## How to add a company, such as Tesla, or an older report
In the Companies panel beside the chat, type the stock ticker (such as TSLA for Tesla), and a fiscal year for an older report, and press Add. The report is fetched from the SEC in one to two minutes, and covers that year and the two before it: 2015 brings 2013, 2014 and 2015. When it is ready, the chat says so and offers questions to start with, also if you left the page meanwhile. The {{max_added}} most recently added reports are kept; older additions are removed. Each visitor can add {{loads_per_hour}} reports an hour.
Link: /

## Where the figures come from
From two sources. Standard figures come from the data that each company files with the SEC together with its report (XBRL). Everything else is read from the text and the tables of the 10-K itself. Each answer links to the report on sec.gov.
Link: /design/how-it-works#routing

## How wrong or made-up numbers are prevented
Every number of an answer must stand in the passage it cites, or be calculated from numbers that do. A calculator written in code does the arithmetic, not the model. Standard figures are compared with the company's SEC data, and the year and the row of a table are checked. An answer that fails a check is withheld. The checks do not catch every mistake, so please check answers that are not SEC verified.
Link: /design/how-it-works#flow

## How accurate it is, with the numbers
On a test set of 623 questions, with the right passages given, the model answered 429 of 530 number questions (81%) correctly, on 40 companies that were not in its training data. When the passages did not hold the answer, it invented a number in 13 of 93 cases (14%), against 70 of 93 (75%) before the training. Finding the right passage is the weaker part: on FinanceBench, a public test set, the whole path from search to answer got 20 of 51 number questions (39%) right, and declined or withheld 24 of 51 (47%). Of the answers shown, 20 of 27 (74%) were right. As the site answers, with standard figures and ratios taken from SEC data, 46 of these 51 were right when each answer was read, and 61 of all 112 FinanceBench questions on annual reports. Given the right passage, 17 of 24 questions for a reason or a description were answered completely. All results, also the weak ones, are published on the Performance page and on the Decisions and experiments page.
Link: /performance#all-150

## How long an answer takes
Answers from SEC data, and single figures that the program can read directly from a table of the report, need no language model and come quickly. An answer that the language model reads from the report takes about 20 seconds, because the model runs on an ordinary processor without a graphics card. Questions that need the model are answered one at a time, so there can be a short wait.
Link: /performance

## Which model it uses
The main chat uses Gemma 4 E2B, a small open model that was fine-tuned for reading annual reports. It runs on the project's own server. {{help_name}}, this help chat, uses a different, larger model from an outside provider through OpenRouter, because it answers questions about {{product}} and not about company figures.
Link: /design/parts#model

## Why this model and not a bigger one, or Llama
Several open models answered the same questions. Llama 3.2 3B, the first choice, read single figures poorly, and four fine-tunes did not make it more accurate. Gemma 4 E2B read single figures well, was fast, and had one clear weakness, calculations in several steps, that training could fix. After the training it answered as many questions correctly as a model twice its size, with no significant difference. A bigger model would answer more slowly on the same server, because reading the report takes most of the time.
Link: /design/decisions#model-choice

## Privacy: what is stored
No account and no name is needed. An anonymous id in a cookie counts how much each browser uses. Questions and pasted text in the main chat may be kept for about five weeks to find errors. Questions to {{help_name}} are sent to an outside AI provider to write the answer, and are kept on the server for {{help_days}} days to improve the help. Please leave out private information in both.
Link: /performance

## Using it from Claude, Cursor, VS Code or your own code
{{product}} is a public MCP server at {{site_url}}/mcp, without sign-in. In Claude: Settings, Connectors, Add custom connector, then paste the address. The MCP Integration page shows the steps for other assistants and an example in Python.
Link: /integrations

## The source code, and how to run it yourself
The code, the tests and the records of all experiments are public under the MIT licence. The README explains how to run it on your own computer.
Link: {{repo_url}}

## Who built it
{{product}} is an independent project by Yoga Suhas. It is not connected with the SEC or with any of the companies.
Link: /design/development

## How it was built
The Development and releases page tells the story step by step: a first version with a baseline, fine-tunes that failed and why, the choice of the base model by measurement, targeted training on a laptop, the calculator, the search, the checks against SEC data, and the delivery to the server. The Performance page gives the test results of each release, also where a score fell, with the reason. The engineering log on GitHub describes every problem with its cause and its test.
Link: /design/development

## How a new version is released, and what happens if it is broken
Every change is tested automatically and first runs on a separate test site. A version tag then moves the same build to the public site. The server checks that the new version works, and goes back to the version before by itself when it does not.
Link: /design/development#releases

## What comes next
The plan in the repository lists the next features: more figures checked against the report, what changed between two annual reports, comparison of companies, an agent for whole tasks, charts, then quarterly reports and a watchlist.
Link: /design/development#next

## Reporting a problem or an idea
Please open an issue in the repository on GitHub, with the question you asked and what you expected.
Link: {{repo_url}}/issues

## New chat, stopping, copying and the theme
"New chat" clears the conversation of the main chat. "Stop" ends a question that is being answered. "Copy" copies an answer with its sources, and a table over several years can be downloaded. The selector at the top right changes between the system, light and dark theme.
Link: /

## Asking about your own text
"Paste report text instead" below the main chat opens a field for a section of an annual report, up to 12,000 characters. The answer then uses only that text. PDF files cannot be uploaded yet.
Link: /
