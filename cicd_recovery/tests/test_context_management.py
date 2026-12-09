import json

import pytest

from agent_framework.core.context_manager import ConversationContextManager
from agent_framework.core.evidence_store import EvidenceStore
from agent_framework.core.models import AgentMessage, MessageRole
from agent_framework.tools.evidence_tools import GetEvidenceTool, ListEvidenceTool


def test_evidence_store_paginates_full_original_result():
    store = EvidenceStore()
    original = {"lines": [f"line-{index}" for index in range(1, 151)]}
    evidence_id = store.add("inspect_file", original)

    first_page = store.get_page(evidence_id, start_line=1, line_count=50)
    second_page = store.get_page(
        evidence_id,
        start_line=first_page["next_start_line"],
        line_count=50,
    )

    assert first_page["has_more"] is True
    assert second_page["start_line"] == first_page["next_start_line"]
    assert second_page["has_more"] is True
    assert "line-1" in first_page["content"]
    assert "line-49" in second_page["content"]
    assert second_page["next_start_line"] > second_page["start_line"]


def test_evidence_index_paginates_all_records():
    store = EvidenceStore()
    ids = [store.add("search_repository", {"index": i}) for i in range(7)]

    page_one = store.list_page(offset=0, page_size=3)
    page_two = store.list_page(
        offset=page_one["next_offset"],
        page_size=3,
    )
    page_three = store.list_page(
        offset=page_two["next_offset"],
        page_size=3,
    )

    actual = [
        item["evidence_id"]
        for page in (page_one, page_two, page_three)
        for item in page["records"]
    ]
    assert actual == ids
    assert page_one["has_more"] is True
    assert page_three["has_more"] is False


def test_evidence_tools_expose_read_only_paged_access():
    store = EvidenceStore()
    evidence_id = store.add("inspect_file", {"output": {"contents": "hello"}})

    index_tool = ListEvidenceTool(store)
    read_tool = GetEvidenceTool(store)

    index = index_tool.execute({"offset": 0, "page_size": 10})
    page = read_tool.execute({
        "evidence_id": evidence_id,
        "field_path": "output.contents",
    })

    assert index["records"][0]["evidence_id"] == evidence_id
    assert page["evidence_id"] == evidence_id
    assert page["content"] == "hello"
    assert "field_path" in read_tool.definition().parameters["properties"]
    assert index_tool.access_level.value == "read_only"
    assert read_tool.access_level.value == "read_only"


def test_context_compaction_preserves_initial_context_and_evidence_reference():
    store = EvidenceStore()
    manager = ConversationContextManager(store)
    initial = "failure details " * 1000
    evidence_id = store.add(
        "inspect_file",
        {"contents": "relevant source", "path": "src/build.py"},
    )
    messages = [
        AgentMessage(role=MessageRole.SYSTEM, content="system instructions"),
        AgentMessage(role=MessageRole.USER, content=initial),
        AgentMessage(
            role=MessageRole.ASSISTANT,
            tool_calls=[],
            content="I need to inspect the build source.",
        ),
        AgentMessage(
            role=MessageRole.TOOL,
            name="inspect_file",
            tool_call_id="call_1",
            content=json.dumps({
                "tool_name": "inspect_file",
                "status": "succeeded",
                "evidence_ref": evidence_id,
                "output": {
                    "truncated_for_model_context": True,
                    "evidence_ref": evidence_id,
                    "preview": "source preview",
                },
            }),
        ),
    ]

    compacted = manager.compact_messages(messages, strength=2)

    assert compacted[0].content == "system instructions"
    assert "Initial context shortened" in compacted[1].content
    joined = "\n".join(message.content or "" for message in compacted)
    assert evidence_id in joined
    assert "get_evidence" in joined
    assert manager.estimate_message_chars(compacted) < manager.estimate_message_chars(messages)
    assert store.get_page(evidence_id)["content"]


def test_context_manager_only_compacts_recognized_size_errors():
    assert not ConversationContextManager.is_context_size_error(
        RuntimeError("Request too large for model on tokens per minute (TPM): Limit 8000, Requested 8657")
    )
    assert ConversationContextManager.is_context_size_error(
        RuntimeError("413 Request Entity Too Large: request body too large")
    )
    assert not ConversationContextManager.is_context_size_error(
        RuntimeError("401 Unauthorized")
    )
    assert not ConversationContextManager.is_context_size_error(
        RuntimeError("429 Too Many Requests: tokens per minute exceeded")
    )
    assert not ConversationContextManager.is_context_size_error(
        RuntimeError("TPM limit reached: Limit 8000, Used 7804, Requested 4478")
    )


def test_evidence_store_rejects_invalid_pagination():
    store = EvidenceStore()
    evidence_id = store.add("tool", {"a": 1})
    with pytest.raises(ValueError):
        store.get_page(evidence_id, start_line=0)
    with pytest.raises(ValueError):
        store.list_page(offset=-1)


def test_evidence_store_paginates_large_nested_text_field():
    store = EvidenceStore()
    source_text = "\n".join(f"source-line-{index}" for index in range(1, 121))
    evidence_id = store.add(
        "inspect_file",
        {"status": "succeeded", "output": {"contents": source_text}},
    )

    page_one = store.get_page(
        evidence_id, field_path="output.contents", start_line=1, line_count=40
    )
    page_two = store.get_page(
        evidence_id,
        field_path="output.contents",
        start_line=page_one["next_start_line"],
        line_count=40,
    )

    assert page_one["content"].splitlines()[0] == "source-line-1"
    assert page_two["content"].splitlines()[0] == "source-line-41"
    assert page_two["has_more"] is True


def test_get_evidence_tool_reads_nested_text_field_and_reports_field_line_count():
    store = EvidenceStore()
    source_text = "\n".join(f"line-{index}" for index in range(1, 9))
    evidence_id = store.add(
        "inspect_file",
        {"output": {"contents": source_text}, "status": "succeeded"},
    )
    tool = GetEvidenceTool(store)

    result = tool.execute({
        "evidence_id": evidence_id,
        "field_path": "output.contents",
        "start_line": 3,
        "line_count": 2,
    })

    assert result["content"] == "line-3\nline-4"
    assert result["total_lines"] == 8
    assert result["has_more"] is True
    assert result["next_start_line"] == 5


def test_evidence_store_keeps_immutable_snapshot_when_caller_mutates_original():
    store = EvidenceStore()
    original = {"output": {"contents": "complete original contents"}}
    evidence_id = store.add("inspect_file", original)
    original["output"]["contents"] = "model preview only"

    page = store.get_page(evidence_id, field_path="output.contents")
    assert page["content"] == "complete original contents"


def test_context_compaction_retains_retrieved_evidence_content():
    store = EvidenceStore()
    manager = ConversationContextManager(store)
    messages = [
        AgentMessage(role=MessageRole.SYSTEM, content="system instructions"),
        AgentMessage(role=MessageRole.USER, content="Investigate missing runtime config."),
        AgentMessage(
            role=MessageRole.TOOL,
            name="get_evidence",
            tool_call_id="call-evidence",
            content=json.dumps({
                "tool_name": "get_evidence",
                "status": "succeeded",
                "output": {
                    "evidence_id": "EV-000004",
                    "field_path": "output.contents",
                    "start_line": 1,
                    "end_line": 3,
                    "total_lines": 3,
                    "content": "const configPath = path.join(sourceDir, 'runtime-config.json');\n"
                              "fs.readFileSync(configPath, 'utf8');\n"
                              "// generated config is expected before build\n",
                },
            }),
        ),
        AgentMessage(
            role=MessageRole.TOOL,
            name="list_evidence",
            tool_call_id="call-index",
            content=json.dumps({
                "tool_name": "list_evidence",
                "status": "succeeded",
                "output": {
                    "records": [
                        {
                            "evidence_id": "EV-000004",
                            "source": "inspect_file",
                            "summary": "frontend/scripts/build.js source code",
                        }
                    ],
                },
            }),
        ),
    ]

    compacted = manager.compact_messages(messages, strength=2)
    compacted_text = "\n".join(message.content or "" for message in compacted)

    assert "runtime-config.json" in compacted_text
    assert "fs.readFileSync" in compacted_text
    assert "EV-000004" in compacted_text
    assert "frontend/scripts/build.js" in compacted_text


def test_normal_finalization_preserves_full_initial_context_and_all_evidence():
    store = EvidenceStore()
    manager = ConversationContextManager(store)
    initial_context = "IMPORTANT_INITIAL_FAILURE_DETAIL " * 400
    first_id = store.add(
        "inspect_file",
        {"file_path": "src/build.py", "contents": "FIRST_EVIDENCE " * 800},
    )
    second_id = store.add(
        "search_repository",
        {"query": "runtime-config.json", "matches": ["SECOND_EVIDENCE"]},
    )
    messages = [
        AgentMessage(role=MessageRole.SYSTEM, content="Investigator system prompt."),
        AgentMessage(role=MessageRole.USER, content=initial_context),
    ]

    final_messages = manager.finalization_messages(messages)
    final_prompt = final_messages[1].content

    assert initial_context in final_prompt
    assert first_id in final_prompt
    assert second_id in final_prompt
    assert "FIRST_EVIDENCE " * 20 in final_prompt
    assert "SECOND_EVIDENCE" in final_prompt
    assert "shortened for finalization" not in final_prompt


def test_normal_finalization_does_not_apply_fixed_evidence_excerpt_limit():
    store = EvidenceStore()
    manager = ConversationContextManager(store)
    long_content = "complete source evidence " * 1200
    evidence_id = store.add(
        "inspect_file",
        {"file_path": "src/build.py", "output": {"contents": long_content}},
    )
    messages = [
        AgentMessage(role=MessageRole.SYSTEM, content="Investigator system prompt."),
        AgentMessage(role=MessageRole.USER, content="Investigate the build failure."),
    ]

    final_messages = manager.finalization_messages(messages)
    final_prompt = final_messages[1].content

    assert evidence_id in final_prompt
    assert long_content in final_prompt


def test_final_report_continuation_context_is_not_clipped():
    store = EvidenceStore()
    manager = ConversationContextManager(store)
    continuation = "FULL_PREVIOUS_REPORT_SECTION " * 500
    messages = [
        AgentMessage(role=MessageRole.SYSTEM, content="System"),
        AgentMessage(role=MessageRole.USER, content="Investigate failure"),
    ]

    final_messages = manager.finalization_messages(
        messages,
        continuation_text=continuation,
    )

    assert continuation in final_messages[1].content
