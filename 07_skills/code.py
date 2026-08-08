"""
s07: Skill Loading — two-level on-demand knowledge injection.

  Layer 1 (cheap, always present):
    SYSTEM prompt includes skill names + one-line descriptions (~100 tokens/skill)
    "Skills available: agent-builder, code-review, mcp-builder, pdf"

  Layer 2 (expensive, on demand):
    Agent calls load_skill("code-review") → full SKILL.md content
    injected via tool_result (~2000 tokens/skill)

  skills/
    agent-builder/SKILL.md
    code-review/SKILL.md
    mcp-builder/SKILL.md
    pdf/SKILL.md

Changes from s06:
  + build_system() — scan skills/ dir at startup, inject catalog into SYSTEM
  + load_skill(name) — return full SKILL.md content via tool_result
  + SKILLS_DIR config
  Loop unchanged: load_skill auto-dispatches via TOOL_HANDLERS.

Run: python s07_skill_loading/code.py
Needs: pip install anthropic python-dotenv pyyaml + ANTHROPIC_API_KEY in .env
"""

import os, subprocess, json, ast,yaml

from anthropic import Anthropic
from dotenv import load_dotenv

from pathlib import Path

# 加载环境变量
load_dotenv(override=True)

if os.getenv("ANTHROPIC_BASE_URL"):
    os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)

# WORKDIR 应该是 /win_projects/vscode_project/learn-claude-code-me, 所以在根目录下 执行 python 07_skills/code.py;
WORKDIR = Path.cwd()
SKILLS_DIR = WORKDIR / "skills"
client = Anthropic(base_url=os.getenv("ANTHROPIC_BASE_URL"))
MODEL = os.environ["MODEL_ID"]
CURRENT_TODOS: list[dict] = []  # s05 change: track current todos in memory


# s07: Skill catalog scan (used by build_system below)
def _parse_frontmatter_from_md(text: str) -> tuple[dict, str]:
    """Parse YAML frontmatter from SKILL.md. Returns (meta, body)."""
    if not text.startswith("---"):
        return {}, text
    # 按照 "---" 分割文本, 取第二部分作为元数据, 第三部分作为正文内容;
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    try:
        meta = yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError:
        meta = {}
    # 返回元数据和正文内容, 去掉前后空格;
    return meta, parts[2].strip()

# Build skill registry at startup (used for safe lookup in load_skill)
# <skill_name, [{"content": raw}, {"description": val}]> where kv includes description, content, etc.
SKILL_REGISTRY: dict[str, dict] = {}


def _scan_skills():
    """Scan skills/ dir, populate SKILL_REGISTRY with name/description/content."""
    if not SKILLS_DIR.exists():
        return
    for d in sorted(SKILLS_DIR.iterdir()):
        if not d.is_dir():
            continue
        manifest = d / "SKILL.md"
        if manifest.exists():
            # 读取 SKILL.md 文件内容, 并解析 YAML frontmatter, 获取技能名称和描述, 填充到 SKILL_REGISTRY 字典中;
            raw = manifest.read_text()
            meta, _ = _parse_frontmatter_from_md(raw)
            name = meta.get("name", d.name)
            desc = meta.get("description", raw.split("\n")[0].lstrip("#").strip())
            SKILL_REGISTRY[name] = {"name": name, "description": desc, "content": raw}

# 扫描 skills/ 持久化目录, 填充 SKILL_REGISTRY 内存字典, 以便后续安全查找和加载技能内容;
_scan_skills()

# 扫描 SKILL_REGISTRY 内存字典;
def list_skills() -> str:
    """List all skills (name + one-line description)."""
    if not SKILL_REGISTRY:
        return "(no skills found)"
    return "\n".join(f"- **{s['name']}**: {s['description']}" for s in SKILL_REGISTRY.values())

# s07: SYSTEM includes skill catalog (cheap — just names + descriptions)
def build_system() -> str:
    """Build SYSTEM prompt with skill catalog injected at startup."""
    catalog = list_skills()
    return (
        f"You are a coding agent at {WORKDIR}. "
        f"Skills available:\n{catalog}\n"
        "Use load_skill to get full details when needed."
    )

SYSTEM = build_system()

# subagent system prompt: no task, no recursion, just execute and summarize
# s06: subagent gets its own system prompt — no task, no recursion
SUB_SYSTEM = (
    f"You are a coding agent at {WORKDIR}."
    "Complete the task you were given, then return a concise summary."
    "Do not delegate further."
)

# ═══════════════════════════════════════════════════════════
#  FROM s02 (unchanged): Tool Implementations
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
#  NEW in s05: todo_write tool — plan only, no execution
# ═══════════════════════════════════════════════════════════
def _normalize_todos(todos):
    if isinstance(todos, str):
        try:
            todos = json.loads(todos)
        except json.JSONDecodeError:
            try:
                todos = ast.literal_eval(todos)
            except (SyntaxError, ValueError):
                return None, "Error: todos must be a list or JSON array string"
    if not isinstance(todos, list):
        return None, "Error: todos must be a list"
    for i, t in enumerate(todos):
        if not isinstance(t, dict):
            return None, f"Error: todos[{i}] must be an object"
        if "content" not in t or "status" not in t:
            return None, f"Error: todos[{i}] missing 'content' or 'status'"
        if t["status"] not in ("pending", "in_progress", "completed"):
            return None, f"Error: todos[{i}] has invalid status '{t['status']}'"
    return todos, None

"""
s05: 样例效果:
run_todo_write([
    {"status": "pending", "content": "写报告"},
    {"status": "in_progress", "content": "修Bug"},
    {"status": "completed", "content": "开会"}
])
## Current Tasks
  [ ] 写报告
  [▸] 修Bug
  [✓] 开会
"""

def run_todo_write(todos: list) -> str:
    global CURRENT_TODOS
    normalized_todos, error = _normalize_todos(todos)
    if error:
        return error
    CURRENT_TODOS = normalized_todos
    lines = ["\n\033[33m## Current Tasks\033[0m"]
    for t in CURRENT_TODOS:
        icon = {
            "pending": " ",
            "in_progress": "\033[36m▸\033[0m",
            "completed": "\033[32m✓\033[0m",
        }[t["status"]]
        lines.append(f"  [{icon}] {t['content']}")
    print("\n".join(lines))
    return f"fun_todo_write: Updated {len(CURRENT_TODOS)} tasks"

# ═══════════════════════════════════════════════════════════
#  NEW in s07: load_skill — runtime full content loading
#  技能内容不是 system prompt 的一部分，它作为一次工具结果进入当前 messages
# ═══════════════════════════════════════════════════════════
def load_skill(name: str) -> str:
    """Load full skill content. Lookup via registry — no path traversal."""
    skill = SKILL_REGISTRY.get(name)
    if not skill:
        return f"Skill not found: {name}"
    return skill["content"]


# ═══════════════════════════════════════════════════════════
#  FROM s02 (unchanged): Tool Definitions & Dispatch
# ═══════════════════════════════════

# Tool definiton: just command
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
    # s05: new tool
    {
        "name": "todo_write",
        "description": "Create and manage a task list for your current coding session.",
        "input_schema": {
            "type": "object",
            "properties": {
                "todos": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "content": {"type": "string"},
                            "status": {
                                "type": "string",
                                "enum": ["pending", "in_progress", "completed"],
                            },
                        },
                        "required": ["content", "status"],
                    },
                }
            },
            "required": ["todos"],
        },
    },
    # s07: skill tool (catalog is already in SYSTEM prompt, this loads full content)
    {"name": "load_skill", "description": "Load the full content of a skill by name.",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},


]

TOOL_HANDLERS = {
    "bash": run_bash,
    "read_file": read_file,
    "write_file": write_file,
    "edit_file": edit_file,
    "glob": run_glob,
    "todo_write": run_todo_write,
    "load_skill": load_skill,
}

# ═══════════════════════════════════════════════════════════
#  NEW in s06: Subagent — fresh messages[], summary only
# ═══════════════════════════════════════════════════════════
SUB_TOOLS = [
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
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "Write content to a file.",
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

# NO "task" tool — prevent recursive spawning
SUB_HANDLERS = {
    "bash": run_bash,
    "read_file": read_file,
    "write_file": write_file,
    "edit_file": edit_file,
    "glob": run_glob,
    # 无执行清单工具, 仅仅是执行任务, 然后返回总结信息;
}

# 不是回传整个 messages 列表,剔除多余信息
def extract_text(messages: list) -> str:
    """Extract text from a list of messages, ignoring tool results."""
    if not isinstance(messages, list):
        return str(messages)
    return "\n".join(getattr(b, "text", "") for b in messages if getattr(b, "type", None) == "text")

# 执行子代理, 传入任务描述, 返回总结信息, 丢弃中间结果;
def spawn_subagent(description: str) -> str:
    """Spawn a subagent with fresh messages[], return summary only."""
    print(f"\n\033[35m[Subagent spawned]\033[0m")
    messages = [{"role": "user", "content": description}]  # fresh context
    # 目前定义 循环30次, 作为安全限制, 避免子代理无限循环调用工具;
    for _ in range(30):  # safety limit
        response = client.messages.create(
            model=MODEL, system=SUB_SYSTEM,
            messages=messages, tools=SUB_TOOLS, 
            max_tokens=8000,
        )
        messages.append({"role": "assistant", "content": response.content})
        if response.stop_reason != "tool_use":
            break

        results = []
        for block in response.content:
            if block.type == "tool_use":
                # Issue 1: subagent also runs hooks (permissions apply) AOP
                blocked = trigger_hooks("PreUseTool", block)
                if blocked:
                    results.append({"type": "tool_result",
                                    "tool_use_id": block.id,
                                    "content": str(blocked)})
                    continue
                handler = SUB_HANDLERS.get(block.name)
                output = handler(**block.input) if handler else f"Unknown: {block.name}"
                # AOP
                trigger_hooks("PostUseTool", block, output)
                print(f"  \033[90m[sub] {block.name}: {str(output)[:100]}\033[0m")
                results.append({"type": "tool_result", 
                                "tool_use_id": block.id,
                                "content": output})
        messages.append({"role": "user", "content": results})

    # Issue 5: fallback if safety limit hit during tool_use
    result = extract_text(messages[-1]["content"])
    if not result:
        # last message is tool_result, look backwards for assistant text
        for msg in reversed(messages):
            if msg["role"] == "assistant":
                result = extract_text(msg["content"])
                if result:
                    break
        if not result:
            result = "Subagent stopped after 30 turns without final answer."
    print(f"\033[35m[Subagent done]\033[0m")
    return result  # only summary, entire message history discarded

# Add task tool to parent's tools
TOOLS.append({
    "name": "task",
    "description": "Launch a subagent to handle a complex subtask. Returns only the final conclusion.",
    "input_schema": {"type": "object", "properties": {"description": {"type": "string"}}, "required": ["description"]},
})
TOOL_HANDLERS["task"] = spawn_subagent

# ═══════════════════════════════════════════════════════════
#  NEW in s03: Three-Gate Permission Pipeline
# ════════════════════════════════════════════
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
    """PreUseTool: check permission before executing a tool."""
    return check_permission(block)

def log_hook(block):
    """PreUseTool: log every tool call."""
    args_preview = str(list(block.input.values())[:2])[:100]
    print(
        f"\033[34m[LOG_Hook] Tool called: {block.name} with input preview: {args_preview}\033[0m"
    )
    return None  # No blocking, just logging

def large_output_hook(block, output):
    """PostUseTool: log large outputs."""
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
#  agent_loop — same as s02, with check_permission() inserted
# ════════════════════════════════════
# ── The core pattern: a while loop that calls tools until the model stops ──
def agent_loop(messages: list):
    rounds_since_todo=0
    while True:
        if rounds_since_todo >= 3 and messages:
            print("\033[33m[Reminder_todo_write] It's been a while since you updated your todos. Please update them.\033[0m"
            )
            messages.append(
                {
                    "role": "user",
                    "content": "<reminder>Update your todos.</reminder>",
                }
            )
            rounds_since_todo = 0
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
        
        rounds_since_todo += 1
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

            # s05: reset nag counter when todo_write is called
            if block.name == "todo_write":
                rounds_since_todo = 0

            print(
                f"\033[32m$ bash_tool_use_output: block.name: {block.name} output: {output[:100]}\033[0m"
            )

            results.append(
                {"type": "tool_result", "tool_use_id": block.id, "content": output}
            )

        messages.append({"role": "user", "content": results})

if __name__ == "__main__":
    print("s07: Skill Loading — catalog in SYSTEM, content on demand")
    print("输入问题. 回车发送, 输入 q 退出. \n")

    """
    cd learn-claude-code
    python 07_skills/code.py

    1.What skills are available?
    2.Load the code-review skill and follow its instructions
    3.I need to do a code review -- load the relevant skill first

    观察重点: Agent 是否直接从 SYSTEM 里的目录知道有哪些技能？需要完整规范时是否出现 [HOOK] load_skill?
    加载后回答是否使用了对应 skill 的说明?
    
    """

    history = []
    while True:
        try:
            query = input("\033[36ms07 >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break

        if query.strip().lower() in ("q", "exit", ""):
            break

        trigger_hooks("UserPromptSubmit", query)
        history.append({"role": "user", "content": query})

        # 进入llm循环, 来回判断;
        agent_loop(history)

        # diy: 每次结果输出, 先打印历史记录, 再打印最终的 llm 输出;
        for m in history:
            print(f"m:{m['content']}")

        # Print the model's final text response
        response_content = history[-1]["content"]
        if isinstance(response_content, list):
            for block in response_content:
                if getattr(block, "type", None) == "text":
                    print(block.text)
        print()
