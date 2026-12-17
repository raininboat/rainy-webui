"""Native Codex integration for the handwriting plugin."""

import asyncio


async def prepare_turn(user_id, files, supported, prompt, images, budget):
    drawings = [file for file in files if file.get('type') == 'handwriting']
    if drawings:
        if not supported:
            raise ValueError('手写图仅支持当前工作区的 Codex 会话。')
        from .store import drawing_images

        rendered, budget = await asyncio.to_thread(drawing_images, user_id, drawings, budget)
        images.extend(rendered)
        if not prompt.strip():
            prompt = '请直接阅读本次手写图并回答图中的问题。'
    return prompt, budget


async def after_delete():
    from .store import reclaim_drawings

    await reclaim_drawings(after_delete=True)
