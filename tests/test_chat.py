"""The Chat panel's engine (agent/chat.py): parsing Claude Code's stream-json output, the
command line it runs, and the ``--chat`` start flag. No real Claude session is started."""

import json

from easy3d.agent import chat
from easy3d.ui.app import chat_request


def lines(*objs):
    return [json.dumps(o) for o in objs]


def kinds(line):
    return [(e.kind, e.text) for e in chat.parse(line)]


def test_a_turn_with_a_tool_call_becomes_chat_events():
    init, delta, sub_delta, tool, result, text, done = lines(
        {"type": "system", "subtype": "init", "session_id": "s-1", "model": "claude-opus-5-5",
         "tools": ["mcp__easy3d__object_add", "mcp__easy3d__screenshot", "mcp__other__x"],
         "mcp_servers": [{"name": "easy3d", "status": "connected"}]},
        {"type": "stream_event", "event": {"type": "content_block_delta",
                                           "delta": {"type": "text_delta", "text": "Adding"}}},
        {"type": "stream_event", "parent_tool_use_id": "t0",
         "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "sub"}}},
        {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "Adding a cube."},
            {"type": "tool_use", "id": "t1", "name": "mcp__easy3d__object_add", "input": {"kind": "CUBE"}}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "Cube (MESH)"},
                                                                      {"type": "image", "data": "x"}]}]}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Done: one cube."}]}},
        {"type": "result", "subtype": "success", "is_error": False, "result": "Done: one cube.", "num_turns": 2},
    )
    (ev,) = chat.parse(init)
    assert ev.kind == "session" and ev.text == "s-1"
    assert ev.data["tools"] == ["object_add", "screenshot"] and ev.data["mcp"] == "connected"
    assert kinds(delta) == [("text", "Adding")]
    assert kinds(sub_delta) == []                                    # a subagent's text is not the reply
    evs = chat.parse(tool)
    assert [(e.kind, e.text) for e in evs] == [("text_done", "Adding a cube."), ("tool", "object_add")]
    assert evs[1].data == {"id": "t1", "input": {"kind": "CUBE"}}
    (res,) = chat.parse(result)
    assert res.kind == "tool_result" and res.text == "Cube (MESH)\n[image]" and res.data == {"id": "t1",
                                                                                           "error": False}
    assert kinds(text) == [("text_done", "Done: one cube.")]
    assert kinds(done) == [("done", "Done: one cube.")]


def test_errors_and_noise():
    (err,) = chat.parse(json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True,
                                    "result": "Not logged in"}))
    assert err.kind == "error" and "Not logged in" in err.text
    assert chat.parse("") == [] and chat.parse('{"type": "rate_limit_event"}') == []
    assert chat.parse("Warning: something")[0].kind == "status"


def test_the_session_gets_only_easy3d_tools_and_no_api_key(monkeypatch, tmp_path):
    monkeypatch.setattr(chat, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(chat, "MCP_FILE", str(tmp_path / "chat_mcp.json"))
    args = chat.claude_args(resume="abc")
    assert args[:2] == ["-p", "--input-format"] and "stream-json" in args
    assert args[args.index("--tools") + 1] == ""                      # no file / shell tools
    assert "--strict-mcp-config" in args and args[args.index("--allowedTools") + 1] == "mcp__easy3d"
    assert args[-2:] == ["--resume", "abc"]
    assert not any("api" in a.lower() and "key" in a.lower() for a in args)
    cfg = json.load(open(tmp_path / "chat_mcp.json"))
    assert cfg["mcpServers"]["easy3d"]["args"][0].endswith("bridge.py")
    assert json.loads(chat.user_line("hi"))["message"] == {"role": "user", "content": "hi"}


def test_find_claude_honours_the_override(monkeypatch, tmp_path):
    exe = tmp_path / "claude.exe"
    exe.write_text("")
    monkeypatch.setenv("EASY3D_CLAUDE", str(exe))
    assert chat.find_claude() == str(exe)


def test_chat_flag():
    assert chat_request(["easy3d"]) is None
    assert chat_request(["easy3d", "--chat"]) == ""
    assert chat_request(["easy3d", "--chat", "make", "a", "street"]) == "make a street"
    assert chat_request(["easy3d", "--chat", "make a street", "--other"]) == "make a street"
