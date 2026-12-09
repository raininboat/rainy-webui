import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createChatGatewaySession } from './chatGatewaySession';

const configUrl = 'https://chat.raininboat.com/api/config';
const expired = () => Response.json({ code: 'session_expired' }, { status: 401 });
beforeEach(() => {
	vi.stubGlobal('location', new URL(configUrl));
});
afterEach(() => {
	vi.unstubAllGlobals();
});

it('confirms parallel socket and API failures once and stops subsequent protected requests', async () => {
	const fetch = vi
		.fn()
		.mockImplementation(async (input: RequestInfo | URL) =>
			String(input) === configUrl ? expired() : new Response(null, { status: 401 })
		);
	const pause = vi.fn();
	const guard = createChatGatewaySession(fetch, pause);
	await Promise.all([guard.socketError(), guard.socketError(), guard.fetch('/api/version')]);
	for (const path of ['/api/v1/auths/', '/_app/version.json']) {
		expect(await (await guard.fetch(path)).json()).toEqual({ code: 'session_expired' });
	}
	expect(pause).toHaveBeenCalledTimes(1);
	expect(fetch).toHaveBeenCalledTimes(2);
	await guard.fetch('https://outside.example/api/config');
	expect(fetch).toHaveBeenCalledTimes(3);
});

it('can reuse a gateway failure after the app consumes the original config response', async () => {
	const fetch = vi.fn(async () => expired());
	const guard = createChatGatewaySession(fetch, vi.fn());
	await (await guard.fetch(configUrl)).json();
	expect((await (await guard.fetch('/api/version')).json()).code).toBe('session_expired');
	expect(fetch).toHaveBeenCalledTimes(1);
});

it('keeps reconnecting after a network failure and confirms expiry only against the gateway', async () => {
	const fetch = vi
		.fn()
		.mockRejectedValueOnce(Error('offline'))
		.mockResolvedValueOnce(expired())
		.mockResolvedValueOnce(Response.json({ ok: true }));
	const pause = vi.fn();
	const guard = createChatGatewaySession(fetch, pause);
	await guard.socketError();
	await guard.socketError();
	expect(fetch).toHaveBeenCalledTimes(1);
	expect((await guard.fetch('/api/v1/machines/example')).status).toBe(401);
	expect(fetch).toHaveBeenCalledTimes(3);
	expect(pause).not.toHaveBeenCalled();
});

it('passes through ordinary API denials without probing the gateway', async () => {
	const fetch = vi.fn(async () => Response.json({ detail: 'Unauthorized' }, { status: 401 }));
	const pause = vi.fn();
	const guard = createChatGatewaySession(fetch, pause);
	expect((await guard.fetch('/api/v1/auths/')).status).toBe(401);
	expect(fetch).toHaveBeenCalledTimes(1);
	expect(pause).not.toHaveBeenCalled();
});
