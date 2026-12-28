"""Offline checks inside the pinned, patched Open WebUI image. No database or inference."""

import ast
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

UTILS = Path("/app/backend/open_webui/utils")
# Load the shared test class against the installed helpers only. The test
# archive contains no checkout copy of localai_tools or the WebUI package.
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(UTILS))
from tool_policy import ToolPolicy as ToolPolicy

middleware = ast.parse((UTILS / "middleware.py").read_text())
tools = ast.parse((UTILS / "tools.py").read_text())


def block(nodes):
    """Run the installed control flow with only the named synthetic dependencies."""
    return compile(ast.Module(nodes, []), "installed.py", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)


class Installed(unittest.IsolatedAsyncioTestCase):
    async def test_folder_boundaries(self):
        (fetch,) = [
            n
            for n in ast.walk(middleware)
            if isinstance(n, ast.If)
            and ast.unparse(n.test) == "folder_id and user"
            and "get_owner_accessible_folder_files" in ast.unparse(n)
        ]
        (lookup,) = [
            n
            for n in ast.walk(middleware)
            if isinstance(n, ast.If)
            and ast.unparse(n.test) == "user and is_saved_chat_id(chat_id)"
            and "get_chat_folder_id" in ast.unparse(n)
        ]
        (fallback,) = [
            n
            for n in ast.walk(middleware)
            if isinstance(n, ast.If)
            and lookup.lineno < n.lineno < fetch.lineno
            and ast.unparse(n.test) == "not folder_id"
        ]
        code = block([lookup, fallback, fetch])
        for saved, supplied, allowed, context, expected in [
            ("red", "blue", True, True, "red"),
            ("blue", "red", True, True, "blue"),
            (None, "blue", True, True, "blue"),
            ("red", None, False, True, None),
            (None, None, True, True, None),
            ("red", None, True, False, None),
        ]:
            with self.subTest(saved=saved, supplied=supplied, allowed=allowed, context=context):
                form = {"files": ["attachment"]}
                meta = {"folder_id": supplied}
                access = AsyncMock(return_value=allowed)
                read = AsyncMock(side_effect=lambda f: f.data["files"])
                await eval(
                    code,
                    dict(
                        metadata=meta,
                        form_data=form,
                        folder_id=None,
                        chat_id="fixture",
                        model={},
                        user=SimpleNamespace(id="test", role="user"),
                        is_saved_chat_id=lambda _: bool(saved),
                        Chats=SimpleNamespace(get_chat_folder_id=AsyncMock(return_value=saved)),
                        Folders=SimpleNamespace(
                            get_folder_by_id=AsyncMock(
                                side_effect=lambda fid: SimpleNamespace(id=fid, data={"files": [fid]})
                            )
                        ),
                        has_folder_access=access,
                        get_owner_accessible_folder_files=read,
                        is_file_context_enabled=lambda *_: context,
                    ),
                )
                self.assertEqual(form["files"], ([expected] if expected else []) + ["attachment"])
                fid = saved or supplied
                self.assertEqual(meta.get("folder_knowledge"), [fid] if allowed and fid else None)
                if not allowed or not fid:
                    read.assert_not_awaited()

    async def test_consent_required_for_both_web_tools(self):
        helpers = [
            n
            for n in ast.walk(tools)
            if isinstance(n, ast.FunctionDef)
            and n.name in {"is_builtin_tool_enabled", "get_model_capability"}
        ]
        self.assertEqual(len(helpers), 2)
        (web,) = [
            n
            for n in ast.walk(tools)
            if isinstance(n, ast.If) and "is_builtin_tool_enabled('web_search')" in ast.unparse(n.test)
        ]
        code = block([*helpers, web])
        for off in ("global", "model", "category", "turn", "permission", None):
            functions = []
            meta = {
                "capabilities": {"web_search": off != "model"},
                "builtinTools": {"web_search": off != "category"},
            }
            await eval(
                code,
                dict(
                    model={"info": {"meta": meta}},
                    features={"web_search": off != "turn"},
                    config={"web.search.enable": off != "global"},
                    builtin_functions=functions,
                    has_user_permission=AsyncMock(return_value=off != "permission"),
                    search_web="search",
                    fetch_url="read",
                ),
            )
            self.assertEqual(functions, [] if off else ["search", "read"], off)

    def test_both_memory_paths_skip_transcript_requests(self):
        guards = [
            n.test
            for n in ast.walk(middleware)
            if isinstance(n, ast.If) and "memory_context_enabled(user, features)" in ast.unparse(n.test)
        ]
        self.assertEqual(len(guards), 2)
        for guard in guards:
            self.assertIsInstance(guard, ast.BoolOp)
            self.assertIsInstance(guard.op, ast.And)
            self.assertEqual(ast.unparse(guard.values[0]), "not localai_transcript")


if __name__ == "__main__":
    unittest.main(verbosity=2)
