"""Terminal chat with the agent, keeping conversation history.

Run from inside the langgraph/ folder:
    python chat.py                      # interactive
    python chat.py "papers on HNSW"     # one question, then exit
"""

import sys
import time
import uuid

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

import settings
from graph import builder

app = builder.compile(checkpointer=InMemorySaver())


def ask(question: str, thread_id: str) -> None:
    start = time.perf_counter()
    config = {"configurable": {"thread_id": thread_id}}
    for update in app.stream(
        {"messages": [HumanMessage(question)]}, config, stream_mode="updates"
    ):
        for node, payload in update.items():
            for msg in payload.get("messages", []):
                if isinstance(msg, AIMessage) and msg.tool_calls:
                    for call in msg.tool_calls:
                        print(f"  -> {call['name']}({call['args']})")
                elif isinstance(msg, ToolMessage):
                    footer = msg.content.strip().splitlines()[-1]
                    print(f"  <- {footer}")
                elif isinstance(msg, AIMessage):
                    print(f"\n{msg.content}\n")
    print(f"  [{time.perf_counter() - start:.1f}s total]\n")


def main() -> None:
    print(f"Model: {settings.LLM_PROVIDER} / {settings.LLM_MODEL}")
    thread_id = str(uuid.uuid4())
    if len(sys.argv) > 1:
        ask(" ".join(sys.argv[1:]), thread_id)
        return
    print("Ask about the papers. 'new' starts a fresh conversation, 'quit' exits.\n")
    while True:
        try:
            question = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if question.lower() in ("quit", "exit"):
            break
        if question.lower() == "new":
            thread_id = str(uuid.uuid4())
            print("(new conversation)\n")
            continue
        if question:
            ask(question, thread_id)


if __name__ == "__main__":
    main()
