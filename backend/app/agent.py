from typing import TypedDict
from langgraph.graph import StateGraph, START, END
from langgraph.types import interrupt, Command

class State(TypedDict, total=False):
    action: str
    payload: dict
    approval: dict
    result: str

def propose(s: State):
    return {"approval": {"action":s["action"],"payload":s["payload"],"reason":"Sensitive or externally visible action"}}
def human_gate(s: State):
    decision=interrupt({"kind":"approval_required","proposal":s["approval"]})
    return {"approval_decision":decision}
def execute(s: State):
    if not s["approval_decision"].get("approved"): return {"result":"Rejected by reviewer"}
    # Allowlisted deterministic actions only; no shell, SQL, or arbitrary URL execution.
    if s["action"] == "export_summary": return {"result":"Approved summary export queued"}
    return {"result":"No executor registered for this action"}
def build_graph(checkpointer):
    g=StateGraph(State); g.add_node("propose",propose); g.add_node("human_gate",human_gate); g.add_node("execute",execute)
    g.add_edge(START,"propose"); g.add_edge("propose","human_gate"); g.add_edge("human_gate","execute"); g.add_edge("execute",END)
    return g.compile(checkpointer=checkpointer)

def begin(graph, thread_id: str, action: str, payload: dict):
    return graph.invoke({"action":action,"payload":payload},{"configurable":{"thread_id":thread_id}})
def decide(graph, thread_id: str, approved: bool, note: str=""):
    return graph.invoke(Command(resume={"approved":approved,"note":note}),{"configurable":{"thread_id":thread_id}})
