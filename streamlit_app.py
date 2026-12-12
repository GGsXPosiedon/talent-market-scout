"""Small UI for the clarification pause and resulting market brief."""

from __future__ import annotations

import json

import streamlit as st
from langgraph.types import Command

from app.graph import build_graph, new_thread_id


st.set_page_config(page_title="Talent Market Scout", page_icon="🔎", layout="wide")
st.markdown(
    """
    <style>
      .block-container {max-width: 1080px; padding-top: 2.2rem;}
      .hero {padding: 1.3rem 1.5rem; border-radius: 16px; background: linear-gradient(120deg,#10263f,#1b4965); color: #f5f9fc; margin-bottom: 1.2rem;}
      .hero h1 {font-size: 2rem; margin: 0 0 .25rem 0;}
      .hero p {color: #d7e5ee; margin: 0;}
      .metric-card {padding: 1rem; border: 1px solid rgba(128,128,128,.25); border-radius: 12px; min-height: 100px;}
      .eyebrow {text-transform: uppercase; letter-spacing: .08em; font-size: .75rem; opacity: .72;}
      .value {font-size: 1.35rem; font-weight: 650; margin-top: .3rem;}
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_resource
def get_graph():
    return build_graph()


def interrupt_payload(result: dict):
    interrupts = result.get("__interrupt__", [])
    if not interrupts:
        return None
    first = interrupts[0]
    return getattr(first, "value", first)


def show_result(result: dict):
    brief = result.get("brief")
    if not brief:
        return
    metrics = next((i for i in brief.get("insights", []) if "unique job postings" in i.get("finding", "")), {})
    count_text = metrics.get("finding", "No posting count")
    outlook = brief.get("hiring_outlook", "Unknown")
    st.markdown("<div class='eyebrow'>Market snapshot</div>", unsafe_allow_html=True)
    left, right = st.columns(2)
    with left:
        st.markdown(f"<div class='metric-card'><div class='eyebrow'>Postings</div><div class='value'>{count_text}</div></div>", unsafe_allow_html=True)
    with right:
        st.markdown(f"<div class='metric-card'><div class='eyebrow'>Hiring outlook</div><div class='value'>{outlook}</div></div>", unsafe_allow_html=True)
    st.markdown("### Brief")
    st.markdown(result.get("brief_markdown", ""))
    st.download_button(
        "Download JSON brief",
        data=json.dumps(brief, indent=2, ensure_ascii=False),
        file_name="talent-market-brief.json",
        mime="application/json",
        use_container_width=False,
    )
    st.download_button(
        "Download Markdown brief",
        data=result.get("brief_markdown", ""),
        file_name="talent-market-brief.md",
        mime="text/markdown",
        use_container_width=False,
    )


st.markdown(
    "<div class='hero'><h1>Talent Market Scout</h1><p>Turn a hiring request into a traceable market brief.</p></div>",
    unsafe_allow_html=True,
)

with st.expander("Before you start", expanded=False):
    st.write("Add your Gemini and Adzuna credentials to a local `.env` file. The sample template is `.env.example`.")
    st.write("The assessment PDF should stay outside the public repository. This app uses current job ads as a directional snapshot, not a measure of candidate supply.")

if "scout_result" not in st.session_state:
    st.session_state.scout_result = None
if "scout_thread_id" not in st.session_state:
    st.session_state.scout_thread_id = None
if "scout_pause" not in st.session_state:
    st.session_state.scout_pause = None

if st.session_state.scout_pause:
    pause = st.session_state.scout_pause
    st.subheader("A little more detail")
    st.caption(pause.get("why", "Please clarify the request so the search is useful."))
    for number, question in enumerate(pause.get("questions", []), start=1):
        st.markdown(f"**{number}. {question}**")
    with st.form("clarification_form"):
        answers = st.text_area("Your answers", placeholder="Answer the questions above in one message.", height=120)
        resume_clicked = st.form_submit_button("Continue search", type="primary")
    if resume_clicked:
        if not answers.strip():
            st.warning("Add an answer before continuing.")
        else:
            try:
                with st.spinner("Resuming the same graph thread…"):
                    graph = get_graph()
                    config = {"configurable": {"thread_id": st.session_state.scout_thread_id}}
                    result = graph.invoke(Command(resume=answers.strip()), config)
                st.session_state.scout_pause = interrupt_payload(result)
                st.session_state.scout_result = result
                st.rerun()
            except Exception as exc:
                st.error(f"The agent could not resume: {exc}")
else:
    with st.form("request_form"):
        request = st.text_input("Hiring request", placeholder="e.g., Data Analyst, Bengaluru")
        use_cache = st.checkbox(
            "Reuse cached Adzuna results",
            value=True,
            help="Cached results use no Adzuna calls and expire after 6 hours by default. Uncheck for a fresh search; each run is capped at 3 calls and the project-wide local budget is capped separately.",
        )
        submitted = st.form_submit_button("Scout the market", type="primary")
    if submitted:
        if not request.strip():
            st.warning("Enter a role and location to start.")
        else:
            try:
                with st.spinner("Reading the request and searching job ads…"):
                    graph = get_graph()
                    thread_id = new_thread_id()
                    config = {"configurable": {"thread_id": thread_id}}
                    result = graph.invoke({"original_request": request.strip(), "use_cache": use_cache}, config)
                st.session_state.scout_thread_id = thread_id
                st.session_state.scout_pause = interrupt_payload(result)
                st.session_state.scout_result = result
                st.rerun()
            except Exception as exc:
                st.error(f"The agent could not complete this run: {exc}")

if st.session_state.scout_result and not st.session_state.scout_pause:
    show_result(st.session_state.scout_result)
    if st.button("Start another market brief"):
        st.session_state.scout_result = None
        st.session_state.scout_thread_id = None
        st.session_state.scout_pause = None
        st.rerun()

