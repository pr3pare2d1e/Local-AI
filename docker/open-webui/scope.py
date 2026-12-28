"""Version-checked adjustments to native file context, tool descriptions and search errors."""
from pathlib import Path


def track_images(root):
    """Patch only the pinned ComfyUI image paths and their WebUI save boundary."""
    images = root.parent / "routers/images.py"
    comfy = root / "images/comfyui.py"
    builtin = root.parent / "tools/builtin.py"
    imports = "from open_webui.utils import localai_jobs\n"
    auth = "{**default_headers, 'Authorization': f'Bearer {api_key}'}"
    patches = [
        (builtin, 1, "async def generate_image(\n",
         imports + "\n@localai_jobs.track(tool=True)\nasync def generate_image(\n"),
        (builtin, 1, "            if db_files is not None:\n                image_files = db_files",
         "            localai_jobs.attached(db_files)\n"
         "            if db_files is not None:\n                image_files = db_files"),
        (builtin, 1, "log.exception(f'generate_image error: {e}')",
         "log.warning('Image tool failed (%s)', type(e).__name__)"),
        (images, 1, "async def image_generations(\n",
         imports + "\n@localai_jobs.track()\nasync def image_generations(\n"),
        (images, 1, "async def image_edits(\n", "@localai_jobs.track()\nasync def image_edits(\n"),
        (images, 2, "    set_audit_model(get_image_model_ref(connection['id'], model))",
         "    localai_jobs.check_connection(connection)\n"
         "    set_audit_model(get_image_model_ref(connection['id'], model))"),
        (images, 2, "                str(uuid.uuid4()),\n                connection['url'],",
         "                localai_jobs.client_id(str(uuid.uuid4())),\n                connection['url'],"),
        (images, 1, "    url = request.app.url_path_for('get_file_content_by_id', id=file_item.id)",
         "    await localai_jobs.stored(file_item, user)\n"
         "    url = request.app.url_path_for('get_file_content_by_id', id=file_item.id)"),
        (images, 1, "                session.get(\n                    data,\n                    headers=headers,",
         "                session.get(\n                    data,\n                    headers=headers,\n"
         "                    allow_redirects=not bool(headers and 'X-LocalAI-Request' in headers),"),
        (images, 1, "log.exception(f'Error loading image data: {e}')",
         "log.warning('Image retrieval failed (%s)', type(e).__name__)"),
        (comfy, 1, "default_headers = {'User-Agent': 'Mozilla/5.0'}",
         imports + "default_headers = {'User-Agent': 'Mozilla/5.0'}"),
        (comfy, 1, "    _, (filename, file_bytes, mime_type) = image_file_item",
         "    _, (filename, file_bytes, mime_type) = image_file_item\n"
         "    filename = localai_jobs.upload_name(filename)"),
        (comfy, 1, "session.post(url, data=form, headers=headers, ssl=AIOHTTP_CLIENT_SESSION_SSL)",
         "session.post(url, data=form, headers=localai_jobs.headers(headers), allow_redirects=False, "
         "ssl=AIOHTTP_CLIENT_SESSION_SSL)"),
        (comfy, 1, "        return await resp.json()", "        return localai_jobs.uploaded(await resp.json())"),
        (comfy, 2, "            f'{ws_url}/ws?clientId={client_id}',\n            headers=headers,",
         "            f'{ws_url}/ws?clientId={client_id}',\n            headers=localai_jobs.headers(headers),"),
        (comfy, 1, "    log.debug('queue_prompt data: %s', p)", "    localai_jobs.submitting()"),
        (comfy, 1, "            json=p,\n            headers=" + auth + ",",
         "            json=p,\n            headers=localai_jobs.headers(" + auth + "),\n"
         "            allow_redirects=False,"),
        (comfy, 1, "    prompt_id = (await queue_prompt(workflow, client_id, base_url, api_key))['prompt_id']",
         "    if localai_jobs.active():\n"
         "        return await localai_jobs.run_prompt(ws, workflow, queue_prompt, get_history)\n"
         "    prompt_id = (await queue_prompt(workflow, client_id, base_url, api_key))['prompt_id']"),
        (comfy, 1, "        f'{base_url}/history/{prompt_id}',\n        headers=" + auth + ",",
         "        f'{base_url}/history/{prompt_id}',\n        headers=localai_jobs.headers(" + auth + "),\n"
         "        allow_redirects=False,"),
        (comfy, 3, "log.debug('Workflow: %s', workflow)", "log.debug('Workflow prepared')"),
    ]
    for url in ("image['url']", "image_url"):
        prefix = "                    " + url + ",\n                    "
        suffix = ",\n                    trusted_base_url=connection['url'],"
        patches.append((images, 1, prefix + "headers" + suffix,
                        prefix + "localai_jobs.download(" + url + ", headers)" + suffix))
    for count, error in [(1, "Error while queuing prompt"), (2, "Failed to connect to WebSocket server"),
                         (1, "Error during image generation"), (1, "Error during image editing")]:
        patches.append((comfy, count, "log.exception(f'" + error + ": {e}')",
                        "log.warning('" + error + " (%s)', type(e).__name__)"))
    for file in (images, comfy, builtin):
        value = file.read_text(encoding="utf-8")
        for target, count, old, new in patches:
            if file == target:
                if value.count(old) != count:
                    raise RuntimeError(f"Recheck image tracking against upstream {file.name}: {old}")
                value = value.replace(old, new)
        compile(value, str(file), "exec")
        file.write_text(value, encoding="utf-8")


def apply(root):
    tools = root / "tools.py"
    middleware = root / "middleware.py"
    search = root.parent / "retrieval/web/searxng.py"
    builtin = root.parent / "tools/builtin.py"
    provider = root.parent / "routers/openai.py"
    for name in ("localai_tools.py", "localai_edits.py", "localai_jobs.py"):
        policy = Path(__file__).with_name(name).read_text(encoding="utf-8")
        compile(policy, name, "exec")
        (root / name).write_text(policy, encoding="utf-8")
    # The upstream fallback without attached knowledge includes every readable
    # collection. Keep all project reads on the current chat's preload path.
    replacements = [
        (root.parent / "main.py", "    async def process_chat(request, form_data, user, metadata, model, tasks=None):",
         "    from open_webui.utils.localai_jobs import chat_turn\n"
         "    @chat_turn\n"
         "    async def process_chat(request, form_data, user, metadata, model, tasks=None):"),
        # Keep the original user request separate from file passages and tool
        # results. Never change saved messages or stored memory entries.
        (middleware, "    if features:\n        if 'voice' in features and features['voice']:",
         "    from open_webui.utils.localai_tools import conversation_lookup, without_recall\n"
         "    localai_transcript = conversation_lookup(get_last_user_message(form_data['messages']))\n"
         "    if localai_transcript:\n"
         "        form_data['messages'] = without_recall(form_data['messages'])\n"
         "    if features:\n        if 'voice' in features and features['voice']:"),
        (middleware, "if not use_builtin_tools and await memory_context_enabled(user, features):",
         "if not localai_transcript and not use_builtin_tools and await memory_context_enabled(user, features):"),
        (middleware, "if use_builtin_tools and not metadata.get('assistant_message_id') and await memory_context_enabled(user, features):",
         "if not localai_transcript and use_builtin_tools and not metadata.get('assistant_message_id') and await memory_context_enabled(user, features):"),
        (root / "images/comfyui.py", """async def comfyui_edit_image(model: str, payload: ComfyUIEditImageForm, client_id, base_url, api_key):
    ws_url = base_url.replace('http://', 'ws://').replace('https://', 'wss://')
    workflow = JSONCodec.loads(payload.workflow.workflow)
    _apply_workflow_nodes(workflow, payload.workflow.nodes, model, payload)""",
         """async def comfyui_edit_image(model: str, payload: ComfyUIEditImageForm, client_id, base_url, api_key):
    from open_webui.utils.localai_tools import guide_edit
    ws_url = base_url.replace('http://', 'ws://').replace('https://', 'wss://')
    workflow = JSONCodec.loads(payload.workflow.workflow)
    _apply_workflow_nodes(workflow, payload.workflow.nodes, model, payload)
    guide_edit(workflow)"""),
        # A small chat model can skip explicit memory or web requests.
        # Keep the owner's selected tools and upstream approvals authoritative.
        (middleware, "                if inlet_filter_tools:\n                    form_data['tools'].extend(inlet_filter_tools)",
         """                if inlet_filter_tools:
                    form_data['tools'].extend(inlet_filter_tools)
                from open_webui.utils.localai_tools import first_tool
                first_tool(form_data, tools_dict)"""),
        # A complete image or memory job should be followed by a text reply.
        # Use Open WebUI's native final round so search can use many steps.
        (middleware, "                        final_answer_requested = bool(stop_reason) or (",
         "                        from open_webui.utils.localai_tools import next_round\n"
         "                        localai_done = next_round(new_form_data, metadata.get('tools', {}), response_tool_calls)\n"
         "                        final_answer_requested = localai_done or bool(stop_reason) or ("),
        # Select only from the authenticated, active parent chain, before it is
        # compacted, extended with alternate replies or stripped of file links.
        (middleware, "    pending_assistant_message = None",
         "    localai_edit = None\n    pending_assistant_message = None"),
        (middleware, "            # Continue: frontend sends assistant_message_id when continuing",
         """            if (metadata['include_file_context'] and metadata.get('message_id')
                    and metadata.get('session_id') and form_data.get('stream')
                    and form_data.get('tool_choice') in (None, 'auto')
                    and not metadata.get('assistant_message_id') and not regeneration_prompt
                    and not is_note_chat):
                from open_webui.utils.localai_edits import prepare
                localai_edit = prepare(db_messages, user_message_id)
            # Continue: frontend sends assistant_message_id when continuing"""),
        (middleware, "                features,\n                model,\n                is_note_chat=is_note_chat,",
         "                {**features, 'image_generation': True} if localai_edit else features,\n"
         "                model,\n                is_note_chat=is_note_chat,"),
        (middleware, "            for name, tool_dict in builtin_tools.items():",
         """            from open_webui.utils.localai_tools import for_turn
            if localai_edit:
                allowed = ('generate_image' in builtin_tools and 'generate_image' not in tools_dict
                           and await Config.get('images.edit.enable'))
                await localai_edit.bind(user, metadata, allowed)
            builtin_tools = for_turn(builtin_tools, prompt, form_data['messages'], localai_edit)
            for name, tool_dict in builtin_tools.items():"""),
        (middleware, "    return form_data, metadata, events, False",
         """    if localai_edit:
        from open_webui.utils.localai_edits import DISABLED
        if not any(t.get('function', {}).get('name') == 'generate_image' for t in form_data.get('tools') or []):
            localai_edit.error = DISABLED
        request.state.localai_turn = (form_data, localai_edit)
    return form_data, metadata, events, False"""),
        # Route the direct command through the native approval, execution and
        # persistence loop. Bind to this payload only, after model access checks.
        (root / "chat.py", "        return await generate_openai_chat_completion(",
         """        turn = getattr(request.state, 'localai_turn', None)
        if turn and turn[0] is form_data:
            del request.state.localai_turn
            response = StreamingResponse(iter(()), media_type='text/event-stream')
            response.localai_edit = turn[1]
            return response
        return await generate_openai_chat_completion("""),
        (middleware, "                    current_usage = await stream_body_handler(response, form_data)",
         """                    edit = getattr(response, 'localai_edit', None)
                    current_usage = {}
                    if edit is None:
                        current_usage = await stream_body_handler(response, form_data)
                    elif not edit.error:
                        tool_calls.append([edit.call(output_id('fc'))])"""),
        (middleware, "                    # The provider error is already shown.",
         """                    if edit is not None:
                        break
                    # The provider error is already shown."""),
        (middleware, "                # Mark all in-progress items as completed",
         """                if edit is not None:
                    text = await edit.reply(request, user, form_data['model'], generate_chat_completion)
                    content_parts.append(text)
                    output.append({'type': 'message', 'id': output_id('msg'), 'status': 'completed',
                                   'role': 'assistant', 'content': [{'type': 'output_text', 'text': text}]})
                    await emit_output()
                # Mark all in-progress items as completed"""),
        (builtin, "            images = await image_edits(",
         "            from open_webui.utils.localai_tools import image_metadata\n"
         "            metadata = image_metadata(metadata)\n"
         "            images = await image_edits("),
        (provider, """        # Check if response is SSE
        if 'text/event-stream' in r.headers.get('Content-Type', ''):
            # If the provider returned an error status with SSE content-type,""",
         """        if r.status in (502, 503, 504) and request_url.startswith("http://text.ai.test:8081/"):
            return JSONResponse(status_code=r.status, content={
                "error": {"message": "The local text model is unavailable. Check llama.cpp on the operations dashboard and retry."}
            })

        # Check if response is SSE
        if 'text/event-stream' in r.headers.get('Content-Type', ''):
            # If the provider returned an error status with SSE content-type,"""),
        (search, "    if filter_list:",
         "    if not results and payload.get('unresponsive_engines'):\n"
         "        raise RuntimeError('Search returned no sources and one or more engines failed.')\n"
         "    if filter_list:"),
        # HTTP exceptions can contain the entire URL, including a private
        # query string. Only the owner needs the request in their saved chat.
        (builtin, "log.exception(f'search_web error: {e}')",
         "log.warning('Public search failed (%s)', type(e).__name__)"),
        (builtin, "log.warning(f'fetch_url error: {e}')",
         "log.warning('Public page fetch failed (%s)', type(e).__name__)"),
        (search, "log.debug('searching %s', query_url)",
         "log.debug('Requesting public results from SearXNG')"),
        (tools, "        return builtin_tools.get(category, default)",
         "        return category in {'memory', 'time', 'web_search', 'image_generation'} and builtin_tools.get(category, default)"),
        (tools, "    return tools_dict\n\n\nasync def _build_builtin_tools(",
         "    from open_webui.utils.localai_tools import compact_tools\n"
         "    return compact_tools(tools_dict)\n\n\nasync def _build_builtin_tools("),
        (middleware, "                    metadata['folder_knowledge'] = await get_owner_accessible_folder_files(folder)",
         """                    scoped_files = await get_owner_accessible_folder_files(folder)
                    if scoped_files and is_file_context_enabled(model, metadata):
                        form_data['files'] = [*scoped_files, *(form_data.get('files') or [])]
                    metadata['folder_knowledge'] = scoped_files"""),
    ]
    for file, old, new in replacements:
        value = file.read_text(encoding="utf-8")
        if value.count(old) != 1:
            raise RuntimeError(f"Recheck project isolation against upstream {file.name}")
        value = value.replace(old, new)
        compile(value, str(file), "exec")
        file.write_text(value, encoding="utf-8")
    track_images(root)


if __name__ == "__main__":
    apply(Path("/app/backend/open_webui/utils"))
