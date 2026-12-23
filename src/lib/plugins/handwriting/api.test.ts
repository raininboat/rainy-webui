import { describe, it, expect, vi, afterEach } from 'vitest';
import { clearAccessToken, setNativeSession } from '$lib/stores/session';
import { canDraw, loadDrawing, prepareDrawings } from './api';

vi.mock('$lib/constants', () => ({ WEBUI_API_BASE_URL: '/api/v1' }));
const model = 'agent:rainy-workspace:codex:test';
const draft = {
	type: 'handwriting',
	itemId: 'local',
	owner: 'me',
	name: 'a.webp',
	draft: 'R2|0:abc'
};
const ink_id = 'a'.repeat(64);

afterEach(() => {
	clearAccessToken(false);
	vi.unstubAllGlobals();
});

describe('handwriting composer', () => {
	it('only offers drawing in one persistent workspace Codex conversation', () => {
		expect(canDraw(false, [model], null)).toBe(true);
		expect(canDraw(true, [model], null)).toBe(false);
		for (const models of [[], [''], ['other'], [model, model], ['agent:other:codex:test']]) {
			expect(canDraw(false, models, 'rainy-workspace')).toBe(false);
		}
	});
	it('keeps ordinary files and replaces only local drawings with private references', async () => {
		const file = { type: 'file', id: 'ordinary' };
		const upload = vi
			.fn()
			.mockResolvedValue(Response.json({ ink_id, size: 1521, used: 80, limit: 100 }));
		vi.stubGlobal('localStorage', { token: 'local' });
		vi.stubGlobal('fetch', upload);
		const { ready, warn } = await prepareDrawings([file, draft], 'me');
		expect(ready[0]).toBe(file);
		expect(ready[1]).toEqual({
			type: 'handwriting',
			ink_id,
			name: 'a.webp',
			size: 1521,
			status: 'uploaded'
		});
		expect(warn).toBe(true);
		expect(upload.mock.calls[0][1].body).toBe(draft.draft);
		expect(upload.mock.calls[0][1].headers).not.toHaveProperty('Authorization');
		await prepareDrawings(ready, 'me');
		expect(upload).toHaveBeenCalledTimes(1);
	});
	it('allows an interrupted batch to retry without losing or disclosing the local draft', async () => {
		const upload = vi
			.fn()
			.mockResolvedValueOnce(Response.json({ ink_id }))
			.mockResolvedValueOnce(Response.json({ detail: 'full' }, { status: 507 }));
		vi.stubGlobal('localStorage', { token: 'local' });
		vi.stubGlobal('fetch', upload);
		const files = [draft, { ...draft, name: 'b.webp' }];
		const original = structuredClone(files);
		await expect(prepareDrawings(files, 'other')).rejects.toThrow();
		expect(upload).not.toHaveBeenCalled();
		await expect(prepareDrawings(files, 'me')).rejects.toThrow('full');
		expect(files).toEqual(original);
	});
});

describe('handwriting originals', () => {
	it('compresses large uploads without changing the local draft and can fall back to raw R2', async () => {
		const fetcher = vi.fn().mockImplementation(() => Promise.resolve(Response.json({ ink_id })));
		vi.stubGlobal('localStorage', { token: 'local' });
		vi.stubGlobal('fetch', fetcher);
		const local = { ...draft, draft: 'R2|0:' + 'a'.repeat(6000) };
		await prepareDrawings([local], 'me');
		const { body, headers } = fetcher.mock.calls[0][1];
		expect(headers['Content-Encoding']).toBe('gzip');
		expect(body.size).toBeLessThan(local.draft.length);
		const unpacked = body.stream().pipeThrough(new DecompressionStream('gzip'));
		expect(await new Response(unpacked).text()).toBe(local.draft);
		vi.stubGlobal('CompressionStream', undefined);
		await prepareDrawings([local], 'me');
		expect(fetcher.mock.calls[1][1].body).toBe(local.draft);
		expect(fetcher.mock.calls[1][1].headers['Content-Encoding']).toBeUndefined();
	});

	it('accepts only WebP originals and uses the native bearer when available', async () => {
		setNativeSession('native', null);
		const fetcher = vi.fn();
		vi.stubGlobal('fetch', fetcher);
		const { signal } = new AbortController();
		for (const type of ['image/webp', 'image/png', 'image/svg+xml']) {
			fetcher.mockResolvedValueOnce(new Response('data', { headers: { 'Content-Type': type } }));
			if (type === 'image/webp') {
				expect((await loadDrawing(ink_id, signal)).type).toBe(type);
				expect(fetcher.mock.calls[0][1].headers.Authorization).toBe('Bearer native');
			} else {
				await expect(loadDrawing(ink_id, signal)).rejects.toThrow();
			}
		}
	});
});
