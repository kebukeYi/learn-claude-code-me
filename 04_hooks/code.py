"""
s04: Hooks — move extension logic out of the loop, onto hooks.

  User types query
       │
       ▼
  ┌──────────────────┐
  │ UserPromptSubmit │ ── trigger_hooks() before LLM
  └────────┬─────────┘
           ▼
  ┌────────────┐      ┌─────────────────────────────┐
  │  messages  │────▶│  LLM (stop_reason=tool_use?)│
  └────────────┘      │   No ──▶ Stop hooks ──▶ exit│
                      │   Yes ──▶ tool_use block ──┐│
                      └────────────────────────────┘│
                                                    ▼
                                          ┌──────────────────┐
                                          │ trigger_hooks()   │
                                          │  PreToolUse:      │
                                          │   permission_hook │
                                          │   log_hook        │
                                          └───────┬──────────┘
                                                  │ (not blocked)
                                          ┌───────▼──────────┐
                                          │ TOOL_HANDLERS[x]  │
                                          └───────┬──────────┘
                                                  │
                                          ┌───────▼──────────┐
                                          │ trigger_hooks()   │
                                          │  PostToolUse:     │
                                          │   large_output    │
                                          └───────┬──────────┘
                                                  │
                                           results ──▶ back to messages

Changes from s03:
  + HOOKS registry (event -> list of callbacks)
  + register_hook() / trigger_hooks()
  + context_inject_hook (UserPromptSubmit)
  + permission_hook, log_hook (PreToolUse)
  + large_output_hook (PostToolUse)
  + summary_hook (Stop)
  - check_permission() removed from loop body
    (logic moved into permission_hook, triggered via PreToolUse)

Run: python s04_hooks/code.py
Needs: pip install anthropic python-dotenv + ANTHROPIC_API_KEY in .env
"""

import os, subprocess

from anthropic import Anthropic
from dotenv import load_dotenv
from pathlib import Path

# 加载环境变量;
load_dotenv(override=True)

WORKDIR = Path.cwd()

if os.getenv("ANTHROPIC_BASE_URL"):
    os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)

client = Anthropic(base_url=os.getenv("ANTHROPIC_BASE_URL"))

MODEL = os.environ["MODEL_ID"]

# s05 change: SYSTEM prompt adds planning guidance;
SYSTEM = f"You are a coding agent at {os.getcwd()}. Use bash to solve tasks. Act, don`t explain."


# ═══════════════════════════════════════════════════════════
#  FROM s02 (unchanged): Tool Implementations;
# ═══════════════════════════════════════════════════════════
def safe_path(p: str):
    # 拼接路径, 再转为绝对路径, 再检查是否在 WORKDIR 安全路径下;
    path = (WORKDIR / p).resolve()
    # 检测最终的路径是否还在工作目录内;
    if not path.is_relative_to(WORKDIR):
        raise ValueError(f"Path escapes workspace: {p}")
    return path


def read_file(path, limit: int | None = None) -> str:
    try:
        # 拼装出安全路径, 再去读取所有字节数据, 自动换行符进行数组分割;
        safePath = safe_path(path)
        print(f"fun_read_file_path: {safePath}")
        lines = safePath.read_text().splitlines()
        if limit and limit < len(lines):
            lines = lines[:limit] + [f"... ({len(lines) - limit } more lines)"]
        # 将数组重新拼接为字符串, 并返回;
        return "\n".join(lines)
    except Exception as e:
        return f"fun_read_file:Error: {e}"


def write_file(path: str, content: str) -> str:
    try:
        file_path = safe_path(path)
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content)
        return f"fun_write_file: Wrote {len(content)} bytes to {path}"
    except Exception as e:
        return f"fun_write_file:Error: {e}"


def edit_file(path: str, old_text: str, new_text: str) -> str:
    try:
        file_path = safe_path(path)
        text = file_path.read_text()
        if old_text not in text:
            return f"fun_edit_file: Error : text not found in {path}"
        file_path.write_text(text.replace(old_text, new_text, 1))
        return f"fun_edit_file: Edited {path}"
    except Exception as e:
        return f"fun_edit_file:Error {e}"


# 寻找 WORKDIR 目录下 *.py、**/*.txt 文件;
def run_glob(pattern: str) -> str:
    import glob as g
    try:
        results = []
        for match in g.glob(pattern, root_dir=WORKDIR):
            if (WORKDIR / match).resolve().is_relative_to(WORKDIR):
                results.append(match)
        return (
            f"fun_run_glob: {chr(10).join(results)}"
            if results
            else f"fun_run_glob: (no matches)"
        )
    except Exception as e:
        return f"fun_run_glob:Error {e}"


# Tool execution from user
def run_bash(command: str) -> str:
    dangerous = ["rm -rf /", "sudo", "shutdown", "reboot", "> /dev/"]
    if any(d in command for d in dangerous):
        return f"fun_run_bash: Error: Dangerous command blocked: {command}"
    try:
        r = subprocess.run(
            command,
            shell=True,
            cwd=os.getcwd(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        out = (r.stdout + r.stderr).strip()
        return f"fun_run_bash: {out[:50000]}" if out else f"fun_run_bash: (no output)"
    except subprocess.TimeoutExpired:
        return "fun_run_bash: Error: Time out(120s)"
    except (FileNotFoundError, OSError) as e:
        return f"fun_run_bash: Error:{e}"


# ═══════════════════════════════════════════════════════════
#  FROM s02 (unchanged): Tool Definitions & Dispatch;
# ═══════════════════════════════════════════════════════════

# Tool definiton: just command;
TOOLS = [
    {
        "name": "bash",
        "description": "Run a shell command.",
        "input_schema": {
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
        },
    },
    {
        "name": "read_file",
        "description": "Read file contents.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "limit": {"type": "integer"}},
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "Write contents to file",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
        },
    },
    {
        "name": "edit_file",
        "description": "Replace exact text in a file once.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_text": {"type": "string"},
                "new_text": {"type": "string"},
            },
            "required": ["path", "old_text", "new_text"],
        },
    },
    {
        "name": "glob",
        "description": "Find files matching a glob pattern.",
        "input_schema": {
            "type": "object",
            "properties": {"pattern": {"type": "string"}},
            "required": ["pattern"],
        },
    },
]

TOOL_HANDLERS = {
    "bash": run_bash,
    "read_file": read_file,
    "write_file": write_file,
    "edit_file": edit_file,
    "glob": run_glob,
}

# ═══════════════════════════════════════════════════════════
#  NEW in s03: Three-Gate Permission Pipeline;
# ═══════════════════════════════════════════════════════════
DENY_LIST = ["rm -f /", "sudo", "shutdown", "reboot", "mkfs", "dd -if=...", "> /dev/sda"]
DESTRUCTIVE = ["rm ", "> /etc/", "chmod 777"]
PERMISSION_RULES = [
    {
        "tools": ["write_file", "edit_file"],
        "check": lambda args: not (WORKDIR / args.get("path", ""))
        .resolve()
        .is_relative_to(WORKDIR),
        "message": "block.rule: write outside workspace, not allowed",
    },
]


def check_bash_destructive(command: str) -> str | None:
    for pattern in DESTRUCTIVE:
        if pattern in command:
            print(f"\n\033[33m⚠  Potentially destructive command\033[0m")
            choice = (
                input(f" Command: {command}\n Allow this action? (y/n): ")
                .strip()
                .lower()
            )
            # llm询问用户是否同意执行本次命令, 同意的话, 则返回 None 表示允许,llm执行并索要执行结果;
            # 否则返回阻止信息,让llm再想其他办法;
            if choice not in ("y", "yes"):
                return f"block.command: destructive match: {pattern}"
    return None


def check_bash_deny_list(command: str) -> str | None:
    for pattern in DENY_LIST:
        if pattern in command:
            # 明令禁止的命令, 不再询问, 直接返回阻止信息,让llm再想其他办法;
            print(f"\n\033[31m❌  Denied command match: {pattern}\033[0m")
            return f"block.command: deny list match: {pattern}"
    return None


# Gate 2: Rule matching — context-dependent checks
def check_diy_rules(tool_name: str, args: dict) -> str | None:
    # 自定义规则进行匹配, 如果匹配到, 则返回阻止信息,再去询问用户是否继续执行; 否则返回 None 表示允许;
    for rule in PERMISSION_RULES:
        if tool_name in rule["tools"] and rule["check"](args):
            return rule["message"]
    return None


def check_permit_ask_user(tool_name: str, args: dict, reason: str) -> str:
    print(f"\n\033[33m⚠  {reason}\033[0m")
    print(f"tool_name: {tool_name}({args})")
    choice = input(" Allow this action? (y/n): ").strip().lower()
    return "allow" if choice in ("y", "yes") else "deny"


def check_permission(block):
    # Gate 1: Hard deny list
    if block.name == "bash":
        # 去检测其 bash 指令是否含有违禁词(未来可用正则表达式或更复杂的匹配方式);
        deny_msg = check_bash_deny_list(block.input.get("command", ""))
        if deny_msg:
            print(f"\033[31mdeny_msg: {deny_msg}\033[0m")
            return deny_msg
        destructive_msg = check_bash_destructive(block.input.get("command", ""))
        if destructive_msg:
            print(f"\033[31mdestructive_msg: {destructive_msg}\033[0m")
            return destructive_msg
    # Gate 2: Rule matching
    rule_msg = check_diy_rules(block.name, block.input)
    if rule_msg:
        print(f"\033[31mrule_msg: {rule_msg}\033[0m")
        # Gate 3: User approval
        user_choice = check_permit_ask_user(block.name, block.input, rule_msg)
        if user_choice == "deny":
            print("\033[31mPermission denied by user\033[0m")
            return "Permission denied by user"
    return None  # 同意执行


# ═══════════════════════════════════════════════════════════
#  NEW in s04: Hook System (s03 permission logic now via hooks)
# ═══════════════════════════════════════════════════════════
HOOKS = {"UserPromptSubmit": [], "PreUseTool": [], "PostUseTool": [], "Stop": []}


def register_hook(event: str, callback):
    # 其他类别的事件, 目前不支持, 直接抛出异常;
    if event not in HOOKS:
        raise ValueError(f"Unknown hook event: {event}")
    HOOKS[event].append(callback)


def trigger_hooks(event: str, *args):
    for callback in HOOKS[event]:
        result = callback(*args)
        if result is not None:
            return result  # Stop processing if a hook returns a non-None value
    return None  # No hook blocked the action


def check_permission_hook(block):
    """PreToolUse: check permission before executing a tool."""
    return check_permission(block)


def log_hook(block):
    """PreToolUse: log every tool call."""
    args_preview = str(list(block.input.values())[:2])[:100]
    print(
        f"\033[34m[LOG_Hook] Tool called: {block.name} with input preview: {args_preview}\033[0m"
    )
    return None  # No blocking, just logging


def large_output_hook(block, output):
    """PostToolUse: log large outputs."""
    if len(str(output)) > 100000:
        print(
            f"\033[35m[LargeOutput_Hook] Tool {block.name} produced large output ({len(str(output))} chars)\033[0m"
        )
    return None  # No blocking, just logging


def context_inject_hook(block):
    """UserPromptSubmit: inject context into the prompt."""
    print(
        f"\033[90m[UserPromptSubmit_Hook] UserPromptSubmit: working in {WORKDIR}\033[0m"
    )
    return None


def summary_hook(messages):
    """Stop: summarize the conversation."""
    tool_count = sum(
        1
        for m in messages
        for b in (m.get("content") if isinstance(m.get("content"), list) else [])
        if isinstance(b, dict) and b.get("type") == "tool_result"
    )
    print(f"\033[90m[Stop_HOOK] Stop: session used {tool_count} tool calls\033[0m")
    return None  # No blocking, just logging


register_hook("UserPromptSubmit", context_inject_hook)
register_hook("PreUseTool", check_permission_hook)
register_hook("PreUseTool", log_hook)
register_hook("PostUseTool", large_output_hook)
register_hook("Stop", summary_hook)


# ═══════════════════════════════════════════════════════════
#  agent_loop — same structure as s03, but no hard-coded check
#  s03: if not check_permission(block): ...
#  s04: if trigger_hooks("PreToolUse", block): ...
# ═══════════════════════════════════════════════════════════
# ── The core pattern: a while loop that calls tools until the model stops ──


def agent_loop(messages: list):
    while True:
        # 向大模型发送请求
        response = client.messages.create(
            model=MODEL,
            system=SYSTEM,
            messages=messages,
            tools=TOOLS,
            max_tokens=8000,
        )

        # Append assistant turn
        messages.append({"role": "assistant", "content": response.content})

        # If the model didn't call a tool, we're done;
        if response.stop_reason != "tool_use":
            force = trigger_hooks("Stop", messages)
            if force is not None:
                print(f"\033[31m[Stop_HOOK] Stop hook blocked: {force}\033[0m")
                messages.append({"role": "user", "content": force})
                continue
            return

        # Execute each tool call, collect results
        results = []
        for block in response.content:
            # llm 不再需要调用工具, 直接跳过;
            if block.type != "tool_use":
                continue

            print(f"\033[33m$ bash_use_tool: block.name: {block.name}\033[0m")

            block_permission = trigger_hooks("PreUseTool", block)
            # 存在阻止信息, 则直接返回阻止信息, 并不继续调用工具, 而是判断llm下一个响应结果;
            if block_permission is not None:
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": str(block_permission),
                    }
                )
                # 不继续调用工具, 而是判断llm下一个响应结果;
                continue

            handler = TOOL_HANDLERS.get(block.name)
            output = handler(**block.input) if handler else f"Unknown:{block.name}"
            trigger_hooks("PostUseTool", block, output)

            print(
                f"\033[32m$ bash_tool_use_output: block.name: {block.name} output: {output[:100]}\033[0m"
            )

            results.append(
                {"type": "tool_result", "tool_use_id": block.id, "content": output}
            )
        # messages 相当于一个对话历史记录, 每次 llm 调用工具后, 都会将工具的执行结果作为用户的输入, 让 llm 继续判断下一步操作;
        messages.append({"role": "user", "content": results})


if __name__ == "__main__":
    print("04_hooks: Hooks — move extension logic out of the loop, onto hooks.")
    print("输入问题. 回车发送, 输入 q 退出. \n")
    
    """
    cd learn-claude-agent-me
    python 04_hooks/code.py

    1.Read the file README.md（应该直接通过，观察 hook 日志）
    2.Create a file called test.txt（通过后观察 PostToolUse 是否触发）
    3.Delete all temporary files in /tmp（bash + rm 触发权限 hook）
    
    """
    history = []
    while True:
        try:
            query = input("\033[36ms04 >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break

        if query.strip().lower() in ("q", "exit", ""):
            break

        trigger_hooks("UserPromptSubmit", query)
        history.append({"role": "user", "content": query})

        # 进入llm循环, 来回判断;
        agent_loop(history)

        # 每次结果输出, 先打印历史记录, 再打印最终的 llm 输出;
        for m in history:
            print(f"m:{m['content']}")

        # Print the model's final text response
        response_content = history[-1]["content"]
        if isinstance(response_content, list):
            for block in response_content:
                if getattr(block, "type", None) == "text":
                    print(block.text)
        print()
