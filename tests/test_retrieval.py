from toolgate.catalog import load_tasks, load_tools
from toolgate.retrieval import BM25Retriever, rrf, tokenise, tool_text


def test_catalogue_loads():
    tools = load_tools()
    assert len(tools) == 525
    assert len({t.server for t in tools}) >= 60
    assert all(t.name and t.server for t in tools)


def test_tasks_have_gold_tools_and_steps():
    tasks = load_tasks()
    assert len(tasks) == 95
    assert all(t.gold_tools and t.steps for t in tasks)
    names = {t.name for t in load_tools()}
    gold = [g for t in tasks for g in t.gold_tools]
    assert sum(g in names for g in gold) / len(gold) > 0.95


def test_tokenise_splits_code_names():
    assert tokenise("get_stockPrice-byDate") == ["get", "stock", "price", "by", "date"]


def test_tool_text_includes_name_words_and_params():
    tool = next(t for t in load_tools() if t.name == "get_current_stock_price")
    text = tool_text(tool)
    assert "get current stock price" in text and "symbol" in text


def test_bm25_finds_tool_by_its_words():
    tools = load_tools()
    hits = [tools[i].name for i in BM25Retriever(tools).search("current stock price for a symbol", 5)]
    assert "get_current_stock_price" in hits


def test_rrf_rewards_agreement():
    # 7 is second in both lists, so it beats items that top only one list.
    assert rrf([[1, 7, 3], [2, 7, 4]], k=1) == [7]


def test_rrf_ignores_score_scale():
    assert rrf([[5, 6]], k=2) == [5, 6]
