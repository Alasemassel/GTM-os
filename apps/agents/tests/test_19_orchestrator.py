"""Ticket 13: one orchestrator per app delegates to a sub-agent per source and keeps search notes between runs."""

import json
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from issue_radar.agents.collector import SOURCE_HINT
from issue_radar.agents.orchestrator import AGENT_SOURCES, NOTES_FILE, ORCHESTRATOR_MARK, orchestrate
from issue_radar.agents.real import RealAgent


class NoSearch:
    def search(self, query, include_domains=None, max_results=8):
        return []


def system_text(messages: list[BaseMessage]) -> str:
    return "\n".join(m.text for m in messages if isinstance(m, SystemMessage))


class ScriptedModel(BaseChatModel):
    """Answers from a script per agent, told apart by their system prompts. An Exception in a script is raised."""

    scripts: dict[str, list[Any]]
    seen: list[tuple[str, str]] = []  # (agent, system prompt)
    tool_results: dict[str, str] = {}  # tool call id -> what the tool answered

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def role(self, messages: list[BaseMessage]) -> str:
        system = system_text(messages)
        if ORCHESTRATOR_MARK in system:
            return "orchestrator"
        return next(source for source in AGENT_SOURCES if SOURCE_HINT[source] in system)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        role = self.role(messages)
        self.seen.append((role, system_text(messages)))
        self.tool_results.update({m.tool_call_id: m.text for m in messages if isinstance(m, ToolMessage)})
        script = self.scripts[role]
        if not script:
            raise AssertionError(f"{role} was called more often than scripted")
        reply = script.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return ChatResult(generations=[ChatGeneration(message=reply)])


def found(url: str, text: str) -> str:
    return json.dumps({"complaints": [{"url": url, "text": text, "summary": "slow withdrawal"}]})


def delegate(source: str, call_id: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": "task", "id": call_id, "args": {"subagent_type": source, "description": f"Find Betterment complaints on {source}"}}])


def tool(name: str, call_id: str, **args) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "id": call_id, "args": args}])


def merged(*items: tuple[str, str]) -> AIMessage:
    return AIMessage(content=json.dumps({"complaints": [{"url": url, "text": "kept", "summary": "s", "source": source} for url, source in items]}))


def run(model: ScriptedModel, memory_dir):
    return orchestrate(model, NoSearch(), "Betterment", memory_dir=memory_dir, sleep=lambda _s: None)


def test_the_orchestrator_delegates_to_every_source(tmp_path):
    model = ScriptedModel(scripts={
        "orchestrator": [delegate("reddit", "1"), delegate("review_sites", "2"), delegate("web", "3"),
                         merged(("https://reddit.com/a", "reddit"), ("https://trustpilot.com/b", "review_sites"))],
        "reddit": [AIMessage(content=found("https://reddit.com/a", "Six days to withdraw"))],
        "review_sites": [AIMessage(content=found("https://trustpilot.com/b", "Fees went up"))],
        "web": [AIMessage(content='{"complaints": []}')],
    })
    result = run(model, tmp_path / "agent-memory")
    assert [item.url for item in result.found["reddit"]] == ["https://reddit.com/a"]
    assert result.found["reddit"][0].text == "Six days to withdraw"  # the sub-agent's words, not the orchestrator's copy
    assert [item.url for item in result.found["review_sites"]] == ["https://trustpilot.com/b"]
    assert result.found["web"] == []
    assert result.failed == {}


def test_a_failing_sub_agent_fails_only_its_source(tmp_path):
    model = ScriptedModel(scripts={
        "orchestrator": [delegate("reddit", "1"), delegate("review_sites", "2"), delegate("web", "3"),
                         merged(("https://reddit.com/a", "reddit"))],
        "reddit": [AIMessage(content=found("https://reddit.com/a", "Six days"))],
        "review_sites": [RuntimeError("search provider down")],
        "web": [AIMessage(content='{"complaints": []}')],
    })
    result = run(model, tmp_path / "agent-memory")
    assert result.failed == {"review_sites": "search provider down"}
    assert len(result.found["reddit"]) == 1
    assert "web" in result.found


def test_a_malformed_final_answer_gets_exactly_one_repair(tmp_path):
    model = ScriptedModel(scripts={
        "orchestrator": [delegate("reddit", "1"), delegate("review_sites", "2"), delegate("web", "3"),
                         AIMessage(content="Here is what I found!"), merged(("https://reddit.com/a", "reddit"))],
        "reddit": [AIMessage(content=found("https://reddit.com/a", "Six days"))],
        "review_sites": [AIMessage(content='{"complaints": []}')],
        "web": [AIMessage(content='{"complaints": []}')],
    })
    result = run(model, tmp_path / "agent-memory")
    assert [item.url for item in result.found["reddit"]] == ["https://reddit.com/a"]
    assert model.scripts["orchestrator"] == []


def test_after_a_failed_repair_the_sub_agents_answers_are_kept(tmp_path):
    model = ScriptedModel(scripts={
        "orchestrator": [delegate("reddit", "1"), delegate("review_sites", "2"), delegate("web", "3"),
                         AIMessage(content="oops"), AIMessage(content="still not json")],
        "reddit": [AIMessage(content=found("https://reddit.com/a", "Six days"))],
        "review_sites": [AIMessage(content='{"complaints": []}')],
        "web": [AIMessage(content='{"complaints": []}')],
    })
    result = run(model, tmp_path / "agent-memory")
    assert [item.url for item in result.found["reddit"]] == ["https://reddit.com/a"]
    assert model.scripts["orchestrator"] == []  # no third try


def test_urls_the_orchestrator_invents_are_dropped(tmp_path):
    model = ScriptedModel(scripts={
        "orchestrator": [delegate("reddit", "1"), delegate("review_sites", "2"), delegate("web", "3"),
                         merged(("https://reddit.com/a", "reddit"), ("https://made-up.com/x", "web"))],
        "reddit": [AIMessage(content=found("https://reddit.com/a", "Six days"))],
        "review_sites": [AIMessage(content='{"complaints": []}')],
        "web": [AIMessage(content='{"complaints": []}')],
    })
    result = run(model, tmp_path / "agent-memory")
    assert result.found["web"] == []


def test_a_source_the_orchestrator_skipped_still_runs(tmp_path):
    model = ScriptedModel(scripts={
        "orchestrator": [delegate("reddit", "1"), merged(("https://reddit.com/a", "reddit"))],
        "reddit": [AIMessage(content=found("https://reddit.com/a", "Six days"))],
        "review_sites": [AIMessage(content=found("https://trustpilot.com/b", "Fees"))],
        "web": [AIMessage(content='{"complaints": []}')],
    })
    result = run(model, tmp_path / "agent-memory")
    assert [item.url for item in result.found["review_sites"]] == ["https://trustpilot.com/b"]
    assert result.found["web"] == []


def test_search_notes_are_loaded_and_only_their_folder_can_be_written(tmp_path):
    memory_dir = tmp_path / "agent-memory"
    memory_dir.mkdir()
    (memory_dir / "search-notes.md").write_text("# Search notes\n- reddit: 'withdrawal pending' finds real posts\n", encoding="utf-8")
    model = ScriptedModel(scripts={
        "orchestrator": [
            tool("write_file", "w1", file_path="/elsewhere.md", content="should not exist"),
            tool("write_file", "w2", file_path="/memory/other-notes.md", content="- web: forums beat news"),
            delegate("reddit", "1"), delegate("review_sites", "2"), delegate("web", "3"),
            merged(),
        ],
        "reddit": [AIMessage(content='{"complaints": []}')],
        "review_sites": [AIMessage(content='{"complaints": []}')],
        "web": [AIMessage(content='{"complaints": []}')],
    })
    run(model, memory_dir)
    first_prompt = next(system for role, system in model.seen if role == "orchestrator")
    assert "'withdrawal pending' finds real posts" in first_prompt
    assert "permission" in model.tool_results["w1"].lower()  # refused, not just kept in memory
    assert (memory_dir / "other-notes.md").read_text(encoding="utf-8") == "- web: forums beat news"
    written = sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*") if path.is_file())
    assert written == ["agent-memory/other-notes.md", "agent-memory/search-notes.md"]


def test_a_new_install_starts_an_empty_notes_file(tmp_path):
    model = ScriptedModel(scripts={
        "orchestrator": [delegate("reddit", "1"), delegate("review_sites", "2"), delegate("web", "3"), merged()],
        "reddit": [AIMessage(content='{"complaints": []}')],
        "review_sites": [AIMessage(content='{"complaints": []}')],
        "web": [AIMessage(content='{"complaints": []}')],
    })
    run(model, tmp_path / "agent-memory")
    assert (tmp_path / "agent-memory" / NOTES_FILE).read_text(encoding="utf-8").startswith("# Search notes")
