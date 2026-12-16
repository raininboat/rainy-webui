import { describe, it, expect, vi, afterEach } from 'vitest';
import { canDraw, prepareDrawings } from './api';

vi.mock('$lib/constants', () => ({ WEBUI_API_BASE_URL: '/api/v1' }));
const model = 'agent:rainy-workspace:codex:test';
const draft = {
	type: 'handwriting',
	itemId: 'local',
	owner: 'me',
	name: 'a.png',
	draft: 'R2|0:abc'
};
const ink_id = 'a'.repeat(64);

afterEach(() => {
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
			name: 'a.png',
			size: 1521,
			status: 'uploaded'
		});
		expect(warn).toBe(true);
		expect(upload.mock.calls[0][1].body).toBe(draft.draft);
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
		const files = [draft, { ...draft, name: 'b.png' }];
		const original = structuredClone(files);
		await expect(prepareDrawings(files, 'other')).rejects.toThrow();
		expect(upload).not.toHaveBeenCalled();
		await expect(prepareDrawings(files, 'me')).rejects.toThrow('full');
		expect(files).toEqual(original);
	});
});
