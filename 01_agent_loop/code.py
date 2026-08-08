"""
s01_agent_loop.py - The Agent Loop
The entire secret of an AI coding agent in one pattern:
    while stop_reason == "tool_use": 当llm返回的结果是 需要调用工具时;
        response = LLM(messages, tools) // 进行本地工具调用;
        execute tools;  执行工具集;
        append results; 添加结果集, llm 根据执行结果进行判断,然后再决定是否继续调用, 最后进行返回;
    +----------+      +-------+      +---------+
    |   User   | ---> |  LLM  | ---> |  Tool   |
    |  prompt  |      |       |      | execute |
    +----------+      +---+---+      +----+----+
                          ^               |
                          |   tool_result |
                          +---------------+
                          (loop continues) llm 循环调用工具, 直到返回设想的结果;
This is the core loop: feed tool results back to the model
until the model decides to stop.
Production agents layer policy, hooks, and lifecycle controls on top.
生产代理将策略、钩子和生命周期控制放在最上面。 哪个最上面?
Usage:
    pip install anthropic python-dotenv
    ANTHROPIC_API_KEY=... python s01_agent_loop/code.py
"""

import os
import subprocess

from anthropic import Anthropic
from dotenv import load_dotenv

from pathlib import Path

# 加载 py 环境变量
load_dotenv(override=True)

if os.getenv("ANTHROPIC_BASE_URL"):
    os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)


client = Anthropic(base_url=os.getenv("ANTHROPIC_BASE_URL"))

MODEL = os.environ["MODEL_ID"]

SYSTEM = f"You are a coding agent at {os.getcwd()}. Use bash to solve tasks. Act, don`t explain."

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
    }
]


# Tool execution from user
def run_bash(command: str) -> str:
    dangerous = ["rm -rf /", "sudo", "shutdown", "reboot", "> /dev/"]
    if any(d in command for d in dangerous):
        return "Error: Dangerous command blocked"
    try:
        r = subprocess.run(
            command,
            shell=True,
            cwd=os.getcwd(),
            capture_output=True,
            text=True,
            timeout=120,
        )
        out = (r.stdout + r.stderr).strip()
        return out[:50000] if out else "(no output)"
    except subprocess.TimeoutExpired:
        return "Error: Time out(120s)"
    except (FileNotFoundError, OSError) as e:
        return f"Error:{e}"


# ── The core pattern: a while loop that calls tools until the model stops ──
def agent_loop(messages: list):
    while True:
        # 向大模型发送请求
        response = client.messages.create(
            model=MODEL,
            system=SYSTEM,
            messages=messages,
            # 本地工具集
            tools=TOOLS,
            max_tokens=8000,
        )
        # Append assistant turn
        messages.append({"role": "assistant", "content": response.content})

        # If the model didn't call a tool, we're done; 比如: 'end_turn', 不再调用工具了;
        if response.stop_reason != "tool_use":
            return

        # Execute each tool call, collect results
        results = []

        # 遍历 llm 返回结果
        for block in response.content:
            # 如果大模型的返回类型是 tool_use
            if block.type == "tool_use":
                # 设置 命令参数 为黄色
                print(f"\033[33m$ {block.input['command']}\033[0m")
                # 提取出 command 内容
                output = run_bash(block.input["command"])
                print(f"run_bash_output: {output[:200]}")
                results.append(
                    {"type": "tool_result", "tool_use_id": block.id, "content": output}
                )

        messages.append({"role": "user", "content": results})


if __name__ == "__main__":
    print("01_agent_loop")
    print("输入问题. 回车发送, 输入 q 退出. \n")
    
    """
    在外层输入调用命令: 运行
    python 01_agent_loop/code.py
    
    1.Create a file called hello.py that prints "Hello, World!"
    2.List all Python files in this directory
    3.What is the current git branch?
    """

    history = []
    while True:
        try:
            query = input("\033[36ms01 >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break

        if query.strip().lower() in ("q", "exit", ""):
            break

        # 用户的输入, 每次都追加;
        history.append({"role": "user", "content": query})

        # 进入llm循环, 来回判断;
        agent_loop(history)

        for m in history:
            print(f"m:{m["content"]}")

        # Print the model's final text response
        response_content = history[-1]["content"]

        if isinstance(response_content, list):
            for block in response_content:
                if getattr(block, "type", None) == "text":
                    print(block.text)
        print()
