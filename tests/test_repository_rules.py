import ast
import io
import re
import tokenize
from pathlib import Path
from uuid import UUID

from langchain_core.messages import AIMessage, HumanMessage

from tests import conftest

FILES = {p: p.read_text() for root in ("app", "evaluation", "tests") for p in Path(root).rglob("*.py")}
TREES = {p: ast.parse(text) for p, text in FILES.items()}


def comments(text):
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type != tokenize.COMMENT:
            continue
        if token.start == (1, 0) and token.string.startswith("#!"):
            continue
        if not re.fullmatch(r"# noqa: [A-Z]+\d+ - \S.*", token.string) or re.search(
            r"#\s*(type|pyright):", token.string
        ):
            yield token.string


def test_req_s00_48_comments_are_rejected():
    assert list(comments("x=1 # comment"))
    assert not list(comments("#!/usr/bin/python\nx='#' # noqa: E501 - long url"))
    assert not {p: c for p, text in FILES.items() if (c := list(comments(text)))}


def test_req_s00_48_type_directives_are_rejected():
    for directive in ("type: ignore", "pyright: ignore", "pyright: basic"):
        assert list(comments("x=1 # " + directive))
        assert not list(comments(f"x='# {directive}'"))


def forbidden_async(path, tree):
    if str(path) in {
        "app/main.py",
        "app/api/chat.py",
        "app/api/operator.py",
        "app/api/admin.py",
        "app/api/middleware.py",
    } or str(path).startswith(("app/gate/", "tests/gate/")):
        return False
    return any(
        isinstance(node, (ast.AsyncFunctionDef, ast.AsyncWith, ast.AsyncFor, ast.Await))
        or isinstance(node, ast.comprehension)
        and node.is_async
        for node in ast.walk(tree)
    )


def test_req_s00_49_async_only_in_allowed_files():
    tree = ast.parse("async def f(): pass")
    for path in ("app/rag/a.py", "tests/api/a.py"):
        assert forbidden_async(path, tree)
    for path in ("app/gate/a.py", "app/api/middleware.py"):
        assert not forbidden_async(path, tree)
    assert not [p for p, t in TREES.items() if forbidden_async(p, t)]


def forbidden_calls(tree):
    return {
        ast.unparse(call.func)
        for fn in ast.walk(tree)
        if isinstance(fn, ast.AsyncFunctionDef)
        for statement in fn.body
        for call in ast.walk(statement)
        if isinstance(call, ast.Call)
    } - {"run_in_threadpool", "gate.run_in_turn", "HTTPException", "datetime.now"}


def test_req_s00_50_async_handler_calls_only_allowed_functions():
    header = "@decorate()\nasync def f(x=default()): "
    assert not forbidden_calls(
        ast.parse(header + "run_in_threadpool(); gate.run_in_turn(); HTTPException(); datetime.now()")
    )
    for call in ("time.sleep", "accounts.user_exists", "worker.run_in_turn"):
        assert forbidden_calls(ast.parse(header + call + "(1)")) == {call}
    for path, tree in TREES.items():
        if path.is_relative_to("app/api") and path.name != "middleware.py":
            assert not forbidden_calls(tree), path


def skips(tree):
    return any(
        re.fullmatch(r"pytest\.(mark\.(skip|skipif|xfail)|skip|xfail|importorskip)|unittest\.skip\w*", ast.unparse(n))
        for n in ast.walk(tree)
        if isinstance(n, ast.Attribute)
    )


def test_req_s00_51_skips_are_rejected():
    assert skips(ast.parse("@pytest.mark.skipif(True)\ndef f(): pass"))
    assert skips(ast.parse("unittest.skipUnless(x)"))
    assert not skips(ast.parse("pytest.mark.integration"))
    assert not [p for p, t in TREES.items() if p.is_relative_to("tests") and skips(t)]


def contract(tree):
    if ast.get_docstring(tree) is None:
        return False
    statements = [s for s in tree.body[1:] if not isinstance(s, (ast.Import, ast.ImportFrom))]
    return (
        not statements
        or len(statements) == 1
        and isinstance(statements[0], ast.Assign)
        and [ast.unparse(t) for t in statements[0].targets] == ["__all__"]
    )


def test_req_s00_52_init_files_hold_only_the_contract():
    assert contract(ast.parse("'Module'\nimport os\n__all__=[]"))
    for extra in ("x=1", "def f(): pass", "__all__=[]\n__all__=[]"):
        assert not contract(ast.parse("'Module'\n" + extra))
    assert not [p for p, t in TREES.items() if p.name == "__init__.py" and p.parts[0] != "tests" and not contract(t)]


def test_req_s00_56_scripted_model_records_calls_and_accepts_tools(scripted_model, anyio_backend):
    assert anyio_backend == "asyncio"
    replies = [AIMessage("one"), AIMessage("two")]
    model = scripted_model(replies).bind_tools([{"name": "example"}])
    inputs = [[HumanMessage("first")], [HumanMessage("second")]]
    assert [model.invoke(messages).text for messages in inputs] == ["one", "two"]
    assert model.calls == inputs


def test_req_s00_56_unique_user_id_is_new_for_each_call(unique_user_id):
    assert unique_user_id.startswith("test-")
    assert UUID(unique_user_id[5:]).version == 4
    assert conftest.unique_user_id.__wrapped__() != unique_user_id
