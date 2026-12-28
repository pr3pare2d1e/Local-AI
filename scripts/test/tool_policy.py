"""Shared assertions for the checkout and the tools installed in Open WebUI.

Each entry point selects its own localai_tools directory before loading this
module. The installed-image check never needs the application database.
"""

from asyncio import run
import json
import unittest
from unittest.mock import AsyncMock

from localai_tools import (
    compact_tools,
    conversation_lookup,
    first_tool,
    for_turn,
    next_round,
    without_recall,
)


class ToolPolicy(unittest.TestCase):
    def test_transcript_lookup_leaves_normal_recall_and_mixed_requests_available(self):
        for text in (
            "What did I say earlier in this chat?",
            "Summarize your last answer.",
            "Quote my very first message.",
            "Use only this thread to find the date.",
            "Based only on this conversation, give the address.",
            "What did we decide in this chat?",
            "Use this chat only, ignore saved preferences.",
            "Which names are in the selected chat?",
            "Quote the attached conversation.",
            "If there's no transcript, tell me you don't know.",
        ):
            self.assertTrue(conversation_lookup(text), text)
        for text in (
            None,
            "",
            "Use my preferences.",
            "What did we save?",
            "Compare my original message to my saved preference.",
            "Compare your last reply with my folder memory.",
            "Compare the transcript to my saved preferences.",
            "Remember the phrase in my first question.",
            "What is my usual size?",
            "Please use these instructions in this chat.",
            "Write a poem in this chat.",
            "Open the document.",
        ):
            self.assertFalse(conversation_lookup(text), text)

    def test_transcript_inference_omits_only_paired_recall(self):
        def call(name, ident):
            return {"id": ident, "function": {"name": name}}

        messages = [
            {"role": "user", "content": [{"type": "text", "text": "Earlier question"}]},
            {"role": "assistant", "content": None, "tool_calls": [call("recall_memories", "m1")]},
            {"role": "tool", "tool_call_id": "m1", "content": "Prior preference"},
            {"role": "assistant", "content": "Visible answer", "tool_calls": [call("recall_memories", "m2")]},
            {"role": "tool", "tool_call_id": "m2", "content": "Updated preference"},
            {"role": "assistant", "tool_calls": [call("recall_memories", "m3"), call("search_web", "s")]},
            {"role": "tool", "tool_call_id": "s", "content": "Selected source"},
            {"role": "tool", "tool_call_id": "m3", "content": "Project preference"},
            {"role": "user", "content": "Summarize the earlier answer"},
        ]
        saved = json.dumps(messages)
        kept = without_recall(messages)
        self.assertEqual(
            kept,
            [
                messages[0],
                {"role": "assistant", "content": "Visible answer"},
                {"role": "assistant", "tool_calls": [call("search_web", "s")]},
                messages[6],
                messages[8],
            ],
        )
        self.assertEqual(without_recall(kept), kept)
        self.assertEqual(json.dumps(messages), saved)

    def test_per_turn_permissions(self):
        write = AsyncMock(return_value="ok")
        tools = {"update_memory": {"callable": write, "spec": {}}, "get_current_timestamp": {}}
        for prompt in (
            "What is the object?",
            "Don't remember my example",
            "I remember the trip.",
            "Do you remember your last chat?",
            "Remember when we went out?",
            "Remember me?",
            "Remember where you found that.",
            "Remember that time we saw a dog",
            "",
            None,
        ):
            self.assertEqual(for_turn(tools, prompt), {})
        self.assertEqual(set(for_turn(tools, "Call get_current_timestamp.")), {"get_current_timestamp"})
        payload = {"tools": [{"function": {"name": "get_current_timestamp"}}]}
        first_tool(payload, for_turn(tools, "Do not call get_current_timestamp."))
        self.assertNotIn("tool_choice", payload)
        clock = for_turn(tools, "Call get_current_timestamp now.")
        first_tool(payload, clock)
        self.assertEqual(payload["tool_choice"]["function"]["name"], "get_current_timestamp")
        self.assertTrue(next_round(payload, clock, [{"name": "get_current_timestamp"}]))
        self.assertEqual(for_turn({}, "Remember my preference."), {})
        for request in (
            "Remember that I prefer tea.",
            "Please remember my preference.",
            "Save this to memory.",
        ):
            tool = for_turn(tools, request)["update_memory"]
            self.assertEqual(set(tool["spec"]["parameters"]["properties"]), {"content"})
            fn = tool["callable"]
            self.assertIn("error", run(fn(operations=[{"action": "remove", "id": "123"}])))
        write.assert_not_called()
        self.assertEqual(run(fn(content="Tea", folder_id="other", action="remove")), "ok")
        self.assertIn("error", run(fn(content="Coffee")))
        write.assert_awaited_once_with(operations=[{"action": "add", "content": "Tea", "type": "user"}])

    def test_authorized_search_sequence(self):
        search = AsyncMock(return_value='[{"title":"First result"}]')
        native = {"search_web": {"callable": search}, "fetch_url": {}}
        prompt = "Please search the web for a public recipe. Read the first page."

        def payload():
            return {"tools": [{"type": "function", "function": {"name": n}} for n in native]}

        for tools in (for_turn({}, prompt), for_turn(native, "Do not search the web."), for_turn(native, "")):
            request = payload()
            first_tool(request, tools)
            self.assertNotIn("tool_choice", request)
        enabled = for_turn(native, prompt)
        self.assertNotIn("localai_search", native["search_web"])
        self.assertFalse(next_round(payload(), {}, [{"name": "search_web"}]))
        empty = {"tools": []}
        first_tool(empty, enabled)
        self.assertNotIn("tool_choice", empty)
        request = payload()
        first_tool(request, enabled)
        self.assertEqual(request["tool_choice"]["function"]["name"], "search_web")
        result = run(enabled["search_web"]["callable"](query="recipe", count=60))
        self.assertIn("First result", result)
        search.assert_awaited_once_with(query="recipe")
        self.assertFalse(next_round(request, enabled, [{"name": "search_web"}]))
        self.assertEqual(request["tool_choice"]["function"]["name"], "fetch_url")
        self.assertTrue(next_round(request, enabled, [{"name": "fetch_url"}]))
        self.assertNotIn("tool_choice", request)
        # Failed engines, no matches and a successful response are distinct.
        for response in ("[]", '{"error":"internal address"}', "unexpected"):
            search.return_value = response
            tools = for_turn(native, prompt)
            request = payload()
            first_tool(request, tools)
            result = run(tools["search_web"]["callable"](query="recipe"))
            self.assertTrue(next_round(request, tools, [{"name": "search_web"}]))
            self.assertNotIn("tool_choice", request)
            if response == "[]":
                self.assertEqual(result, "[]")
            else:
                self.assertNotIn("internal address", result)
                self.assertIn("unavailable", json.loads(result)["error"])
        self.assertTrue(enabled["search_web"]["localai_search"]["found"])

    def test_native_tools_only_narrow(self):
        disabled = (
            "search_chats",
            "view_chat",
            "query_knowledge_bases",
            "manage_automation",
            "search_notes",
            "query_chat_files",
            "search_memories",
            "execute_code",
        )
        self.assertEqual(compact_tools({k: {} for k in disabled}), {})
        timestamp = {"callable": object(), "spec": {"parameters": {"properties": {"days_ago": {}}}}}
        tools = compact_tools({"get_current_timestamp": timestamp})
        self.assertIs(tools["get_current_timestamp"]["callable"], timestamp["callable"])
        self.assertEqual(tools["get_current_timestamp"]["spec"]["parameters"]["properties"], {})
        self.assertIn("days_ago", timestamp["spec"]["parameters"]["properties"])
        self.assertNotIn("search_web", tools)
        timestamp["spec"]["parameters"]["required"] = ["other"]
        self.assertRaises(ValueError, compact_tools, {"get_current_timestamp": timestamp})
