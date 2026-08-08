"""
s02: Tool Use — 在 s01 基础上新增 4 个工具 + 分发映射。
运行: python s02_tool_use/code.py
需要: pip install anthropic python-dotenv + .env 中配置 ANTHROPIC_API_KEY
本文件 = s01 的全部代码 + 以下新增:
  + run_read / run_write / run_edit / run_glob 四个工具实现
  + TOOL_HANDLERS 分发映射（替代 s01 中硬编码的 run_bash 调用）
  + safe_path 路径安全校验
循环本身（agent_loop）与 s01 完全一致。
"""

import os;
import subprocess;

from anthropic import Anthropic;
from dotenv import load_dotenv;

from pathlib import Path;

# 加载环境变量
load_dotenv(override=True);

# WORKDIR 应该是 /win_projects/vscode_project/learn-claude-code-me, 所以在根目录下 执行 python 02_some_tools/code.py, 02_some_tools 是子目录;
WORKDIR = Path.cwd()

if os.getenv("ANTHROPIC_BASE_URL"):
    os.environ.pop("ANTHROPIC_AUTH_TOKEN",None);

client = Anthropic(base_url=os.getenv("ANTHROPIC_BASE_URL"));

MODEL = os.environ["MODEL_ID"];

SYSTEM = f"You are a coding agent at {os.getcwd()}. Use bash to solve tasks. Act, don`t explain."

# Tool definiton: just command
TOOLS = [
{"name":"bash","description":"Run a shell command.","input_schema":{ "type":"object", "properties":{"command":{"type":"string"}}, "required":["command"]}},
{"name":"read_file","description":"Read file contents.","input_schema":{"type":"object","properties":{"path":{"type":"string"},"limit":{"type":"integer"}},"required":["path"]}},
{"name":"write_file","description":"Write contents to file","input_schema":{"type":"object","properties":{"path":{"type":"string"},"content":{"type":"string"}},"required":["path","content"]}},
{"name":"edit_file","description":"Replace exact text in a file once.","input_schema":{"type": "object", "properties": {"path": {"type": "string"}, "old_text": {"type": "string"}, "new_text": {"type": "string"}}, "required": ["path", "old_text", "new_text"]}},
{"name":"glob","description":"Find files matching a glob pattern.","input_schema":{"type": "object", "properties": {"pattern": {"type": "string"}}, "required": ["pattern"]}},
];



def safe_path(p:str):
    # 硬拼路径, 再转为绝对路径, 再检查是否在 WORKDIR 下;
    path=(WORKDIR/p).resolve()
    # 检测最终的路径是否还在工作目录内
    if not path.is_relative_to(WORKDIR):
        raise ValueError(f"Path escapes workspace: {p}")
    return path

def read_file(path, limit : int | None=None)->str:
    try:
        # 拼装出安全路径, 再去读取所有字节数据, 再自动换行符进行数组分割;
        safePath=safe_path(path)
        print(f"read_file: {safePath}")
        lines=safePath.read_text().splitlines()
        if limit and limit<len(lines):
            lines=lines[:limit] + [f"... ({len(lines) - limit } more lines)"]
            # 将数组重新拼接为字符串, 并返回;
        return "\n".join(lines)
    except Exception as e:
        return f"read_file:Error: {e}"

def write_file(path:str, content:str)-> str: 
    try:
        file_path=safe_path(path)
        file_path.parent.mkdir(parents=True,exist_ok=True)
        file_path.write_text(content)
        return f"Wrote {len(content)} bytes to {path}"
    except Exception as e:
        return f"write_file:Error: {e}"

def edit_file(path:str,old_text:str, new_text:str)->str:
    try:
        file_path=safe_path(path)
        text=file_path.read_text()
        if old_text not in text:
            return f"Error : text not found in {path}"
        file_path.write_text(text.replace(old_text,new_text,1))
        return f"Edited {path}"
    except Exception as e:
        return f"edit_file:Error {e}"
    
    
# 寻找 WORKDIR 目录下 *.py、**/*.txt 文件
def run_glob(pattern:str)->str:
    import glob as g
    try:
        results=[]
        for match in g.glob(pattern,root_dir=WORKDIR):
            if(WORKDIR/match).resolve().is_relative_to(WORKDIR):
                results.append(match)
        return "\n".join(results) if results else "(no matches)"
    except Exception as e:
        return f"run_glob:Error {e}"


# Tool execution from user
def run_bash(command:str)->str:
    dangerous=["rm -rf /","sudo","shutdown","reboot","> /dev/"];
    if any(d in command for d in dangerous):
        return "Error: Dangerous command blocked";
    try:
        r = subprocess.run(command, 
                           shell=True, 
                           cwd=os.getcwd(),
                           capture_output=True,
                           text=True,
                           encoding="utf-8",
                           errors="replace",
                           timeout=120);
        out=(r.stdout+r.stderr).strip()
        return out[:50000] if out else "(no output)"
    except subprocess.TimeoutExpired:
        return "Error: Time out(120s)"
    except (FileNotFoundError,OSError) as e:
        return f"Error:{e}"

TOOL_HANDLERS={
    "bash":run_bash,"read_file":read_file,"write_file":write_file, "edit_file":edit_file,"glob":run_glob,
}

# ── The core pattern: a while loop that calls tools until the model stops ──
def agent_loop(messages:list):
    while True:
        # 向大模型发送请求
        response = client.messages.create(model=MODEL,
                                          system=SYSTEM,
                                          messages=messages, 
                                          tools=TOOLS,
                                          max_tokens=8000,)
        # Append assistant turn
        messages.append({"role":"assistant","content":response.content})
        
        # If the model didn't call a tool, we're done
        if response.stop_reason != "tool_use":
            return
        
        # Execute each tool call, collect results
        results=[]
        for block in response.content:
            if block.type == "tool_use":
                print(f"\033[33m$ {block.name}\033[0m")
                # 
                handler = TOOL_HANDLERS.get(block.name)
                output = handler(**block.input) if handler else f"Unknown:{block.name}"
                print(str(output)[:200])
                results.append({
                    "type":"tool_result",
                    "tool_use_id":block.id,
                    "content":output})
                
        messages.append({"role":"user","content":results})


if __name__ =="__main__":
    print("02_some_tools_WORKDIR:",WORKDIR)
    # WORKDIR: /win_projects/vscode_project/learn-claude-code-me
    print("输入问题. 回车发送, 输入 q 退出. \n")
    """
    cd learn-claude-code-me
    python 02_some_tools/code.py

    1.Read the file README.md and tell me what this project is about
    2.Create a file called test.py that prints "hello", then read it back
    3.Find all Python files in this directory
    4.Read both README.md and requirements.txt, then create a summary file
    """

    history=[]
    while True:
        try:
            query = input("\033[36ms02 >> \033[0m")
        except(EOFError, KeyboardInterrupt):
            break

        if query.strip().lower() in ("q","exit",""):
            break

        history.append({"role":"user","content":query})

        # 进入llm循环, 来回判断;
        agent_loop(history)


        # 每次结果输出, 先打印历史记录, 再打印最终的 llm 输出;
        for m in history:
            print(f"m:{m["content"]}")
        
        # Print the model's final text response
        response_content = history[-1]["content"]
        if isinstance(response_content,list):
            for block in response_content:
                if getattr(block,"type",None) == "text":
                    print(block.text)
        print()


