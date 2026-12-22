"""Keep Codex history out of Open Terminal's size-limited JSON frames."""


async def resume_thread(client, params, options):
    params = {**params, 'threadId': options['resume'], 'excludeTurns': True}
    if not options.get('fork'):
        return await client.request('thread/resume', params)

    last_turn = options.get('resume_at')
    result = await client.request('thread/fork', {**params, 'lastTurnId': last_turn})
    if last_turn:
        # Verify the fork point before sending a prompt. Older servers may still return full turns.
        thread = result['thread']
        turns = thread.get('turns')
        if turns:
            latest = turns[-1]
        else:
            page = await client.request(
                'thread/turns/list',
                {'threadId': thread['id'], 'sortDirection': 'desc', 'limit': 3, 'itemsView': 'notLoaded'},
            )
            recent = page.get('data') or []
            latest = recent[0] if recent else {}
        if latest.get('id') != last_turn:
            raise ValueError('Could not verify the Codex fork point. No message was sent.')
    return result
