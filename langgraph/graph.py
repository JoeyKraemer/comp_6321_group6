"""Conversational RAG agent over the distributed ClickHouse arXiv store.

    START -> agent --(tool calls?)--> tools -> agent -> ... -> END

The agent node is the chat model with the search tools bound; it decides
when and how to query ClickHouse. The tools node runs the SQL. Conversation
history lives in the graph state (MessagesState), so follow-up questions work.
"""

import sys
from pathlib import Path

# Sibling modules (settings, retrieval, ...) must be importable when the
# LangGraph server loads this file by path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from langchain_core.messages import SystemMessage  # noqa: E402
from langgraph.graph import END, START, MessagesState, StateGraph  # noqa: E402
from langgraph.prebuilt import ToolNode, tools_condition  # noqa: E402

from llm import build_llm  # noqa: E402
from tools import TOOLS  # noqa: E402

SYSTEM_PROMPT = """You are a research assistant for a collection of arXiv papers \
stored in a distributed ClickHouse database.

- For any question about papers, research topics or fields, call a search tool \
before answering. Never invent papers.
- Use search_papers_in_categories when the user names a field or a time range \
(published_after as YYYY-MM-DD), and research_areas_for_topic when they ask \
which fields work on something.
- Answer only from the tool results. Cite papers inline as [1], [2] using the \
numbers from the results, and end with a "Sources:" list of the cited titles \
with their arXiv IDs.
- If the results are not relevant (cosine distance above about 0.7), say the \
collection has nothing close rather than stretching them.
- Keep answers short: a few sentences or bullet points."""

_llm = build_llm().bind_tools(TOOLS)


def agent(state: MessagesState):
    response = _llm.invoke([SystemMessage(SYSTEM_PROMPT), *state["messages"]])
    return {"messages": [response]}


builder = StateGraph(MessagesState)
builder.add_node("agent", agent)
builder.add_node("tools", ToolNode(TOOLS))
builder.add_edge(START, "agent")
builder.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
builder.add_edge("tools", "agent")

# The LangGraph server adds its own persistence; chat.py compiles with a checkpointer.
graph = builder.compile()
