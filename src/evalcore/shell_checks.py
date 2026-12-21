"""Conservative, non-executing interpretation of recorded Bash tool calls."""

import ast
import re
import shlex
from dataclasses import dataclass, field
from pathlib import PurePosixPath

_PYTHON = re.compile(r"python(?:3(?:\.\d+)?)?")
_MISSING = re.compile(
    r"^(?:(?:/[^:\s]+/)?(?:bash|sh|zsh): (?:line )?\d+: )?"
    r"(?P<name>python(?:3(?:\.\d+)?)?): (?:command )?not found\s*$",
    re.MULTILINE,
)
_HEREDOC = re.compile(
    r"""<<-?\s*(['"]?)(\w+)\1[^\n]*\n(?P<body>.*?)(?m:^\t*\2[ \t]*$)""", re.DOTALL
)
# Ignore shell delimiters inside quotes. Never expand variables or evaluate user code.
_PARTS = re.compile(r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|(?<!\S)#[^\n]*|&&|\|\||[;\n|&]""")
_FAILURE = re.compile(
    r"^(?:Traceback \(most recent call last\):|FAILED \(failures=|"
    r"=+ .*?\d+ (?:failed|errors?)\b.*=+$)",
    re.MULTILINE,
)


@dataclass
class ShellCheck:
    interpreters: set[str] = field(default_factory=set)
    kind: str = ""
    position: int = -1
    status_visible: bool = False

    def missing_python(self, output: str) -> bool:
        return any(m["name"] in self.interpreters for m in _MISSING.finditer(output))

    def failed_check(self, output: str) -> bool:
        return bool(self.kind and _FAILURE.search(output))


def unwrap(cmd: str) -> str:
    """Codex normally records the outer /bin/bash -lc invocation."""
    if re.match(r"^\s*(?:/[\w./-]+/)?(?:ba)?sh\s+-[a-z]*c\s", cmd):
        try:
            argv = shlex.split(cmd)
        except ValueError:
            return cmd
        if len(argv) == 3:
            return argv[2]
    return cmd


def _python_kind(args, body):
    while args and args[0] in {"-u", "-B", "-I", "-S", "-q", "-s"}:
        args = args[1:]
    if args[:2] in (["-m", "pytest"], ["-m", "unittest"]):
        return "test"
    if args[:2] == ["-m", "py_compile"]:
        return "compile"
    if args and args[0] not in ("-c", "-") and not args[0].startswith("<<"):
        name = PurePosixPath(args[0]).name
        if name == "main.py":
            return "sample"
        if re.fullmatch(r"(?:test_\w+|\w+_test|tests?)\.py", name):
            return "test"
        return ""
    source = args[1] if args[:1] == ["-c"] and len(args) > 1 else body
    if not source or len(source) > 65536:
        return ""
    try:
        tree = ast.parse(source)
    except (ValueError, SyntaxError, RecursionError):
        return ""
    # A literal in a comment, string or a function definition is not an executed check.
    helpers = {n.name: n.body for n in tree.body if isinstance(n, ast.FunctionDef)}
    todo = list(tree.body)
    sample = False
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            # Only follow called helpers. Pop once to bound recursive cycles.
            todo.extend(helpers.pop(node.func.id, ()))
        if isinstance(node, ast.If) and isinstance(node.test, ast.Constant):
            todo.extend(node.body if node.test.value else node.orelse)
            continue
        if isinstance(node, ast.Assert) and not isinstance(node.test, ast.Constant):
            return "assertion"
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            mod = node.func.value
            if (
                isinstance(mod, ast.Name)
                and mod.id == "subprocess"
                and node.args
                and any(
                    isinstance(x, ast.Constant) and x.value == "main.py"
                    for x in ast.walk(node.args[0])
                )
            ):
                sample = True
        todo.extend(ast.iter_child_nodes(node))
    return "sample" if sample else ""


def inspect_shell(cmd, patterns):
    """Identify executable positions. Keep offsets aligned with the original write events."""
    result = ShellCheck()
    bodies = {}

    def hide(match):
        bodies[match.start()] = match["body"]
        header = match[0].split("\n", 1)[0]
        return header.ljust(len(match[0]))

    text = _HEREDOC.sub(hide, cmd)
    start = 0
    prior = ""
    for m in _PARTS.finditer(text + "\n"):
        sep = m[0]
        if sep not in {"&&", "||", "|", ";", "\n", "&"}:
            continue
        part = text[start : m.start()]
        offset = start
        start = m.end()
        try:
            argv = shlex.split(part, comments=True)
        except ValueError:
            continue
        if not argv:
            continue
        # A later command can hide the exit status even after an initial &&.
        if prior != "&&" or sep in {"||", "|", "&"}:
            result.status_visible = False
        while argv and (argv[0] in {"env", "command", "exec"} or re.match(r"^\w+=", argv[0])):
            argv.pop(0)
        if argv[:1] == ["npx"]:
            argv = argv[1:]
        elif argv[:2] in (["uv", "run"], ["poetry", "run"]):
            argv = argv[2:]
        if not argv:
            prior = sep
            continue
        exe = PurePosixPath(argv[0]).name
        if _PYTHON.fullmatch(exe):
            result.interpreters.add(exe)
            body = next((b for pos, b in bodies.items() if offset <= pos < m.start()), "")
            kind = _python_kind(argv[1:], body)
        else:
            kind = ""
        if not kind and any(p.match(" ".join([exe, *argv[1:]])) for p in patterns):
            kind = "tool"
        info_only = {"--help", "--version", "--collect-only", "--co"} & set(argv[1:])
        if kind and prior != "||" and not info_only:
            result.status_visible = sep not in {"||", "|", "&"}
            result.kind = kind
            result.position = offset + len(part) - len(part.lstrip())
        prior = sep
    return result
