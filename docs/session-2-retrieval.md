# Session 2: tool retrieval

Code: [`catalog.py`](../src/toolgate/catalog.py) loads the tools and tasks,
[`retrieval.py`](../src/toolgate/retrieval.py) has BM25, dense and hybrid search,
[`eval_retrieval.py`](../scripts/eval_retrieval.py) scores them. Data:
[LiveMCPBench](../data/livemcpbench/NOTICE.md), 525 tools on 69 MCP servers and
95 tasks, each annotated with the tools it needs (3 to 6 per task).

## The four things to know

1. **What we index per tool:** its name split into words, its server, its
   description and its parameter names. Tool names are code
   (`get_stock_price_by_date`), so both the tokeniser and the text split them.
2. **BM25** scores keyword overlap, weighting rare words up, capping repeats
   (`k1`) and not favouring long descriptions (`b`).
3. **Dense** embeds the query and each tool with a small model
   (bge-small, 384 dimensions) and compares by cosine similarity. bge expects
   an instruction prefix on queries but not on documents.
4. **Hybrid** runs both and merges the ranked lists with reciprocal rank
   fusion: each list gives an item 1/(60 + rank). It uses only ranks, so BM25
   scores and cosine similarities never need to be on the same scale.

## What the eval found

Full numbers in [`retrieval-eval.json`](retrieval-eval.json). 94 tasks (one has
no gold tool in the catalogue).

**One query per task does not work.**

| Whole task as one query | recall@5 | recall@10 | recall@20 | all tools found in top 10 |
|---|---|---|---|---|
| BM25 | 0.31 | 0.37 | 0.49 | 17% |
| Dense | 0.41 | 0.46 | 0.56 | 23% |
| Hybrid | 0.35 | 0.50 | 0.60 | 28% |

**One query per step works much better, with fewer tools returned.**

| One query per step, top 3 each | recall | all tools found | tools returned per task |
|---|---|---|---|
| BM25 | 0.65 | 45% | 7.9 |
| Dense | 0.70 | 54% | 7.7 |
| Hybrid | 0.70 | 52% | 7.9 |

- **The query matters more than the method.** A task needs 3 to 6 different
  tools, and one embedding of the whole request can only point one way.
  Splitting into steps lifts recall from about 0.46 to 0.70 while returning
  fewer tools (8 instead of 10). For Toolgate this means the graph should plan
  steps first and retrieve per step, which is the "Plan next call" node.
- **Dense beats BM25 here.** Requests use everyday words ("make a report"),
  tool descriptions use other words, and embeddings bridge that.
- **Hybrid helps for longer lists, not the top 5.** At k=5, fusion lets BM25's
  noisier hits push out good dense hits; at k=10 and 20 hybrid is best. Per
  step, it ties with dense.
- **About half of the tasks still miss a tool.** This is the ceiling to work
  on: the step queries here are the annotators' (an upper bound), and some gold
  tools are generic ones like `read_file` that many tools look like.

**Our HNSW on real tool embeddings (answers session 1's Q2):**

| ef_search | recall@10 vs exact | distance computations per query |
|---|---|---|
| 10 | 0.959 | 176 |
| 20 | 0.990 | 249 |
| 40 | 0.999 | 357 |
| 80 | 1.000 | 465 |

With M=16, `ef_search=40` matches exact search on 99.9% of results. That's
also pgvector's default. Real text embeddings are the easy case from session 1.

## Your questions

1. The eval says "plan steps, then retrieve per step". What could go wrong if
   the agent writes bad step queries, and how would you measure that, given
   that here the steps came from annotators?
2. Hybrid is worse than dense at k=5 but better at k=20. Which k would you use
   when the retrieved tools go into the model's prompt, and why?
3. 13 tool names exist on more than one server (for example two `read_file`
   tools). Why does that matter for a risk gate, not just for retrieval?
