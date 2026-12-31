import asyncio
from pathlib import Path

from fivehive_mcp.resource_files import resource_text
from fivehive_mcp.source_documents import snapshot_from_document
from fivehive_mcp.validation import validate, validate_artifact


def chapter(text="It’s DNA → RNA, with <b>emphasis</b>."):
    return {"time": 1, "version": "2.30.2", "blocks": [{"id": "p1", "type": "paragraph", "data": {"text": text}}]}


def test_valid_unicode_is_preserved_but_corruption_is_blocked():
    assert validate("chapter", chapter()) == []
    assert "TEXT_ENCODING_CORRUPTION" in {d["code"] for d in validate("chapter", chapter("Itâ€™s DNA"))}
    assert "LITERAL_NEWLINE_ESCAPE" in {d["code"] for d in validate("chapter", chapter(r"DNA\n"))}
    assert validate("chapter", chapter("DNA\nRNA")) == []


def test_tab_local_images_survive_normalization():
    source = {"documentId": "doc", "tabs": [{"tabId": "t.0", "title": "Article", "inlineObjects": {
        "img1": {"inlineObjectProperties": {"embeddedObject": {"description": "DNA", "imageProperties": {"contentUri": "https://example.org/dna.png"}}}}
    }, "body": {"content": [{"sectionBreak": {}}, {"paragraph": {"elements": [{"inlineObjectElement": {"inlineObjectId": "img1"}}]}}]}}]}
    snapshot = snapshot_from_document(source)
    assert not snapshot["diagnostics"]
    assert snapshot["assets"][0]["contentUri"] == "https://example.org/dna.png"
    assert snapshot["assets"][0]["description"] == "DNA"
    diagnostics = validate_artifact("chapter", chapter(), {"sourceMap": [], "assetBindings": []}, snapshot)
    assert {d["code"] for d in diagnostics} >= {"SOURCE_NODE_UNMAPPED", "SOURCE_IMAGE_UNBOUND"}


def test_unresolved_record_is_not_a_resolution_just_because_it_has_a_pointer():
    snapshot = {"normalized": [{"nodeId": "n1", "runs": [{"content": "Missing paragraph"}]}]}
    manifest = {"sourceMap": [{"nodeId": "n1", "manifestPointer": "/resolutions/0"}], "resolutions": [{"nodeId": "n1", "status": "unresolved", "reason": "Content missing"}]}
    assert "UNRESOLVED_RESOLUTION" in {d["code"] for d in validate_artifact("chapter", chapter(), manifest, snapshot)}


def test_question_card_requires_complete_buffers_and_answer_references():
    content = chapter()
    buffer = lambda value: {"value": value, "files": []}
    question = {"type": "mcq", "question": buffer("Which?"), "options": [
        {"id": "a", "value": buffer("A")}, {"id": "b", "value": buffer("B")}
    ], "answers": ["2"], "content": buffer(""), "explanation": buffer("A is incorrect. Source.\n\nB is correct. Source."), "topic": "source-topic"}
    content["blocks"].append({"id": "q1", "type": "questionsAddCard", "data": {"instanceId": "unique-1", "questions": [question]}})
    assert validate("chapter", content) == []
    for bad in (["b"], ["3"], ["0"], ["missing"]):
        question["answers"] = bad
        assert "INVALID_QUESTION" in {d["code"] for d in validate("chapter", content)}, bad
def test_porting_reference_matches_canonical_document():
    canonical = Path(__file__).resolve().parents[1] / "docs" / "google-docs-porting-reference.md"
    assert resource_text("porting-reference.md") == canonical.read_text(encoding="utf-8")


def test_mcp_stdio_serves_instruction_and_schema_resources():
    import json
    import os
    import sys
    from jsonschema import Draft202012Validator
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def check():
        async with stdio_client(StdioServerParameters(command=sys.executable, args=["-B", "-m", "fivehive_mcp.server"], env={**os.environ, "FIVEHIVE_MCP_LEGACY_TOOLS": "1"})) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                result = await client.call_tool("instructions", {"content_type": "chapter"})
                assert not result.is_error
                payload = result.structured_content or json.loads(result.content[0].text)
                assert payload["contentType"] == "chapter"
                delivered = await client.read_resource("fivehive://instructions")
                assert payload["workflow"] == "".join(part.text for part in delivered.contents)

                for uri, filename in (
                    ("fivehive://editorial-standards", "editorial-standards.md"),
                    ("fivehive://porting-reference", "porting-reference.md"),
                ):
                    resource = await client.read_resource(uri)
                    assert "".join(part.text for part in resource.contents) == resource_text(filename)

                for content_type in ("chapter", "test", "frq"):
                    resource = await client.read_resource(payload["schemaUris"][content_type])
                    schema = json.loads(resource.contents[0].text)
                    Draft202012Validator.check_schema(schema)

    asyncio.run(check())


def test_mcp_stdio_default_tools_are_the_text_draft_surface():
    import os
    import sys
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def check():
        env = {k: v for k, v in os.environ.items() if k not in {"FIVEHIVE_MCP_LEGACY_TOOLS", "FIVEHIVE_MCP_MANUAL_TOOLS"}} | {"FIVEHIVE_MCP_MANUAL_TOOLS": "1"}
        async with stdio_client(StdioServerParameters(command=sys.executable, args=["-B", "-m", "fivehive_mcp.server"], env=env)) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                names = {tool.name for tool in (await client.list_tools()).tools}
                assert names == {"doctor", "connect_website", "exchange_website", "disconnect", "list_destinations",
                     "port_documents", "read_layouts", "arrange_ports", "repair_ports", "read_ports", "flag_lines", "start_port", "read_draft_text", "read_source_text", "edit_draft", "write_draft", "batch_edit_draft", "replace_draft_lines", "check_port", "finish_port", "port_status", "read_port_report", "review_port_finding", "review_port_findings", "recheck_port_preview", "read_port_source", "copy_port_source", "remember_port_settings", "crop_choice_images", "confirm_choice_crops"}
                tools = {tool.name: tool for tool in (await client.list_tools()).tools}
                schema = tools['batch_edit_draft'].input_schema
                assert schema['properties']['edits']['type'] == 'array'
                invalid = await client.call_tool('batch_edit_draft', {'edits': [
                    {'old_text': 'x', 'new_text': 'y', 'expected_matches': True}
                ]})
                assert invalid.is_error

    asyncio.run(check())
