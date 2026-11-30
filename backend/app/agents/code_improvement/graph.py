"""
Code Improvement Studio LangGraph workflow — a separate StateGraph with its own state
schema. It shares no nodes, edges or state with the six-agent analysis pipeline
(app/agents/graph.py), which is left untouched.

    START → validate_input ─(failed)──────────────────────────────┐
                 │                                                 │
                 ▼                                                 │
          inspect_environment → select_capabilities → assess_original
                                                         │         │
                                                         ▼         │
                                   ┌──────────► improve_iteration  │
                                   └─(n < 3)────────────┤          │
                                                        ▼ (n = 3)  │
                                   final_assessment → generate_report → finalize → END
"""

from __future__ import annotations

import functools

from langgraph.graph import END, StateGraph

from app.agents.code_improvement import nodes
from app.agents.code_improvement.context import StudioContext
from app.agents.code_improvement.state import CodeImprovementState


def build_code_improvement_graph(ctx: StudioContext):
    """Compile a workflow bound to one run's dependencies (LLM, sandbox, store, emitter)."""
    graph = StateGraph(CodeImprovementState)

    def bind(fn):
        return functools.partial(fn, ctx=ctx)

    graph.add_node("validate_input", bind(nodes.validate_input))
    graph.add_node("inspect_environment", bind(nodes.inspect_environment))
    graph.add_node("select_capabilities", bind(nodes.select_capabilities))
    graph.add_node("assess_original", bind(nodes.assess_original))
    graph.add_node("improve_iteration", bind(nodes.improve_iteration))
    graph.add_node("final_assessment", bind(nodes.final_assessment))
    graph.add_node("generate_report", bind(nodes.generate_report))
    graph.add_node("finalize", bind(nodes.finalize))

    graph.set_entry_point("validate_input")
    graph.add_conditional_edges(
        "validate_input",
        lambda s: "finalize" if s.get("status") == "failed" else "inspect_environment",
        {"finalize": "finalize", "inspect_environment": "inspect_environment"},
    )
    graph.add_edge("inspect_environment", "select_capabilities")
    graph.add_edge("select_capabilities", "assess_original")
    graph.add_edge("assess_original", "improve_iteration")
    graph.add_conditional_edges(
        "improve_iteration",
        nodes.should_continue,
        {"improve_iteration": "improve_iteration", "final_assessment": "final_assessment"},
    )
    graph.add_edge("final_assessment", "generate_report")
    graph.add_edge("generate_report", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile()


def run_workflow(initial_state: CodeImprovementState, ctx: StudioContext) -> CodeImprovementState:
    return build_code_improvement_graph(ctx).invoke(initial_state, config={"recursion_limit": 40})
