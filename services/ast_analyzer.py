"""Static Python AST analyzer extracting structural code evidence without execution."""

import ast

from src.models.schemas import ASTSymbolInfo, ParsedSourceFile


class ASTAnalysisError(ValueError):
    """Raised when a Python source file cannot be statically parsed by AST."""


def _collect_args(args: ast.arguments) -> list[str]:
    names: list[str] = []
    for arg in getattr(args, "posonlyargs", []):
        names.append(arg.arg)
    for arg in args.args:
        names.append(arg.arg)
    if args.vararg:
        names.append(f"*{args.vararg.arg}")
    for arg in args.kwonlyargs:
        names.append(arg.arg)
    if args.kwarg:
        names.append(f"**{args.kwarg.arg}")
    return names


def _safe_unparse(node: ast.AST, max_len: int = 90) -> str:
    try:
        text = ast.unparse(node).strip()
    except Exception:
        text = type(node).__name__
    return text if len(text) <= max_len else text[: max_len - 3] + "..."


def _count_body_constructs(node: ast.AST) -> tuple[int, int, int, int]:
    conds = 0
    loops = 0
    returns = 0
    exceptions = 0
    for child in ast.walk(node):
        if isinstance(child, (ast.If, ast.Match)):
            conds += 1
        elif isinstance(child, (ast.For, ast.AsyncFor, ast.While)):
            loops += 1
        elif isinstance(child, ast.Return):
            returns += 1
        elif isinstance(child, (ast.Try, ast.ExceptHandler, ast.Raise)):
            exceptions += 1
    return conds, loops, returns, exceptions


def analyze_python_source(file_path: str, source_code: str) -> ParsedSourceFile:
    """Parse a single Python file with ast.parse and extract structural evidence."""
    try:
        tree = ast.parse(source_code, filename=file_path)
    except SyntaxError as exc:
        raise ASTAnalysisError(
            f"Python syntax error in '{file_path}' at line {exc.lineno}: {exc.msg}"
        ) from exc

    imports: list[str] = []
    classes: list[ASTSymbolInfo] = []
    functions: list[ASTSymbolInfo] = []
    methods: list[ASTSymbolInfo] = []
    conditionals: list[str] = []
    loops: list[str] = []
    returns: list[str] = []
    exception_handlers: list[str] = []

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            c_conds, c_loops, c_rets, c_excs = _count_body_constructs(node)
            classes.append(
                ASTSymbolInfo(
                    kind="class",
                    name=node.name,
                    qualified_name=node.name,
                    arguments=[],
                    start_line=node.lineno,
                    end_line=getattr(node, "end_lineno", node.lineno),
                    conditionals_count=c_conds,
                    loops_count=c_loops,
                    returns_count=c_rets,
                    exception_handlers_count=c_excs,
                )
            )
            for member in node.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    m_conds, m_loops, m_rets, m_excs = _count_body_constructs(member)
                    methods.append(
                        ASTSymbolInfo(
                            kind="method",
                            name=member.name,
                            qualified_name=f"{node.name}.{member.name}",
                            arguments=_collect_args(member.args),
                            start_line=member.lineno,
                            end_line=getattr(member, "end_lineno", member.lineno),
                            conditionals_count=m_conds,
                            loops_count=m_loops,
                            returns_count=m_rets,
                            exception_handlers_count=m_excs,
                        )
                    )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            f_conds, f_loops, f_rets, f_excs = _count_body_constructs(node)
            functions.append(
                ASTSymbolInfo(
                    kind="function",
                    name=node.name,
                    qualified_name=node.name,
                    arguments=_collect_args(node.args),
                    start_line=node.lineno,
                    end_line=getattr(node, "end_lineno", node.lineno),
                    conditionals_count=f_conds,
                    loops_count=f_loops,
                    returns_count=f_rets,
                    exception_handlers_count=f_excs,
                )
            )

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = ", ".join(alias.name for alias in node.names)
            imports.append(f"L{node.lineno}: import {names}")
        elif isinstance(node, ast.ImportFrom):
            names = ", ".join(alias.name for alias in node.names)
            mod = node.module or ""
            imports.append(f"L{node.lineno}: from {mod} import {names}")
        elif isinstance(node, ast.If):
            conditionals.append(f"L{node.lineno}: if {_safe_unparse(node.test)}")
        elif isinstance(node, ast.Match):
            conditionals.append(f"L{node.lineno}: match {_safe_unparse(node.subject)}")
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            loops.append(
                f"L{node.lineno}: for {_safe_unparse(node.target)} in {_safe_unparse(node.iter)}"
            )
        elif isinstance(node, ast.While):
            loops.append(f"L{node.lineno}: while {_safe_unparse(node.test)}")
        elif isinstance(node, ast.Return):
            val = _safe_unparse(node.value) if node.value is not None else "None"
            returns.append(f"L{node.lineno}: return {val}")
        elif isinstance(node, ast.ExceptHandler):
            exc_type = _safe_unparse(node.type) if node.type is not None else "Exception"
            exception_handlers.append(f"L{node.lineno}: except {exc_type}")
        elif isinstance(node, ast.Raise):
            exc_expr = _safe_unparse(node.exc) if node.exc is not None else "re-raise"
            exception_handlers.append(f"L{node.lineno}: raise {exc_expr}")

    return ParsedSourceFile(
        file_path=file_path,
        line_count=len(source_code.splitlines()),
        imports=imports,
        classes=classes,
        functions=functions,
        methods=methods,
        conditionals=conditionals,
        loops=loops,
        returns=returns,
        exception_handlers=exception_handlers,
        source_code=source_code,
    )


def analyze_project_sources(files: dict[str, str]) -> list[ParsedSourceFile]:
    """Run static AST extraction across all ingested Python files."""
    if not files:
        raise ASTAnalysisError("No Python source files provided for AST analysis.")
    return [
        analyze_python_source(path, code)
        for path, code in sorted(files.items(), key=lambda pair: pair[0])
    ]
