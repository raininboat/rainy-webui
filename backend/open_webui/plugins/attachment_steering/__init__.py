"""Use native Codex steering for Rainy chat attachments at the normal text steering points."""

import asyncio

from open_webui.plugins.handwriting import prepare_turn
from open_webui.utils.rainy_chat_attachments import MACHINE_ID


def _staged_prompt(attachments, owner, files):
    # Resolve by opaque id, never by a client-supplied path or URL. Send only this batch.
    for file in files:
        record = attachments.store.get(file['attachment_id'], owner, MACHINE_ID)
        if file.get('id') != record.id or file.get('path') != str(record.path):
            raise ValueError('Invalid staged attachment reference')
    return attachments.attachment_prompt({'files': files}, [], owner, MACHINE_ID)


async def steer_attachments(request, user, output, ended, queued, budget):
    """True only after the active Codex turn has accepted the entire pending batch."""
    if output.state.get('provider') != 'codex' or output.state.get('machine_id') != MACHINE_ID:
        return False
    staged, files = [], []
    for message in queued:
        if (message.get('meta') or {}).get('internal') or message.get('user_id') != user.id:
            return False
        for file in message.get('files') or []:
            if not isinstance(file, dict) or file.get('status') != 'uploaded':
                return False
            if file.get('type') == 'filesystem':
                if file.get('machine_id') != MACHINE_ID or not file.get('attachment_id') or file.get('session_id'):
                    return False
                staged.append(file)
            elif file.get('type') != 'handwriting':
                return False
            files.append(file)

    from open_webui.routers import rainy_chat_attachments as attachments
    from open_webui.utils.subagents import get_queued_messages

    chat_id, reply_id = output.metadata['chat_id'], output.metadata['message_id']
    await attachments.authorize_machine(request, user, MACHINE_ID)
    await attachments.require_upload_permission(user)
    hint = await asyncio.to_thread(_staged_prompt, attachments, user.id, staged) if staged else ''
    prompt = '\n\n'.join(message.get('content', '') for message in queued)
    images = []
    prompt, _ = await prepare_turn(user.id, files, True, prompt, images, budget)

    # Upload validation and image encoding can overlap edits, cancellation or the agent resuming output.
    if queued != await get_queued_messages(chat_id, user.id, reply_id):
        return False
    if ended.is_set() or output.metadata['message_id'] != reply_id or not output.can_steer():
        return False
    await output.steer(prompt + hint, list(dict.fromkeys(images)))
    return True


def carry_pending_messages(messages, reply, assistant):
    """Keep user input queued during the app-server round trip on the active reply."""
    moved, remaining = [], []
    for child_id in reply['childrenIds']:
        child = messages.get(child_id) or {}
        meta = child.get('meta') or {}
        if (
            child.get('role') == 'user'
            and child.get('parentId') == reply['id']
            and meta.get('status') == 'pending'
            and not meta.get('internal')
        ):
            child['parentId'] = assistant['id']
            assistant['childrenIds'].append(child_id)
            moved.append(child)
        else:
            remaining.append(child_id)
    reply['childrenIds'] = remaining
    return moved
