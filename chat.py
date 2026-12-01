"""Chat mit der Bibliothek ueber Claude Code im Hintergrund (nutzt das Claude-Abo, kein API-Key).

Startet `claude -p` mit nur dem Bibliotheks-MCP-Server und reicht die Antwort als Events weiter.
"""
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CHAT_DIR = os.path.join(HERE, "chat")  # eigenes Arbeitsverzeichnis, damit die Chat-Sessions getrennt liegen
MCP_CONFIG = os.path.join(CHAT_DIR, "mcp.json")
PROMPT_FILE = os.path.join(CHAT_DIR, "system_prompt.txt")
SERVER = "bibliothek"
# Tools, deren book_id als "benutzte Quelle" angezeigt wird
SOURCE_TOOLS = {"get_book", "read_book", "search_in_book"}

SYSTEM_PROMPT = """You are the librarian of the user's personal book library on their reMarkable tablet.
Answer questions only with the help of the library tools: start with search_passages to find relevant passages across all books, then read the surrounding pages where needed.
Answer in the language of the question, clearly and not too long. Cite book and page for every statement about content, e.g. (Author, Title, p. 12).
If the library has nothing on a question, say so honestly instead of answering from general knowledge - mark general knowledge clearly.
"""


def claude_exe():
    """Native claude.exe hinter dem npm-Wrapper, sonst was im PATH liegt."""
    wrapper = shutil.which("claude")
    if not wrapper:
        raise RuntimeError("Claude Code (claude) wurde nicht gefunden.")
    native = os.path.join(os.path.dirname(wrapper), "node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe")
    return native if os.path.exists(native) else wrapper


def _prepare():
    os.makedirs(CHAT_DIR, exist_ok=True)
    python = sys.executable.replace("pythonw.exe", "python.exe")  # dasselbe Python/venv wie die App
    config = {"mcpServers": {SERVER: {"command": python, "args": [os.path.join(HERE, "mcp_server.py")]}}}
    with open(MCP_CONFIG, "w", encoding="utf-8") as f:
        json.dump(config, f)
    with open(PROMPT_FILE, "w", encoding="utf-8") as f:
        f.write(SYSTEM_PROMPT)


def stream_chat(question, session_id=None):
    """Liefert Events: text, break, tool, done, error."""
    _prepare()
    cmd = [
        claude_exe(), "-p",
        "--output-format", "stream-json", "--verbose", "--include-partial-messages",
        "--mcp-config", MCP_CONFIG, "--strict-mcp-config",
        "--tools", "", "--allowedTools", f"mcp__{SERVER}",
        "--append-system-prompt-file", PROMPT_FILE,
    ]
    if session_id:
        cmd += ["--resume", session_id]
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    proc = subprocess.Popen(
        cmd, cwd=CHAT_DIR, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=flags,
    )
    proc.stdin.write(question.encode("utf-8"))
    proc.stdin.close()
    had_text = False
    done = False
    try:
        for raw in proc.stdout:
            try:
                ev = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            kind = ev.get("type")
            if kind == "stream_event":
                inner = ev.get("event", {})
                if inner.get("type") == "content_block_start" and inner["content_block"].get("type") == "text" and had_text:
                    yield {"t": "break"}
                elif inner.get("type") == "content_block_delta" and inner["delta"].get("type") == "text_delta":
                    had_text = True
                    yield {"t": "text", "v": inner["delta"]["text"]}
            elif kind == "assistant":
                for block in ev["message"]["content"]:
                    if block.get("type") == "tool_use":
                        name = block["name"].split("__")[-1]
                        yield {"t": "tool", "name": name, "input": block.get("input", {}),
                               "source": name in SOURCE_TOOLS}
            elif kind == "result":
                done = True
                yield {"t": "done", "session": ev.get("session_id"), "error": ev.get("is_error"),
                       "text": ev.get("result") if ev.get("is_error") else None}
        proc.wait()
        if not done:
            err = proc.stderr.read().decode("utf-8", "replace").strip()
            yield {"t": "error", "v": err or f"Claude wurde mit Code {proc.returncode} beendet."}
    finally:
        if proc.poll() is None:
            proc.kill()
