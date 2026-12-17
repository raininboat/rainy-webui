import { describe, expect, it, vi } from 'vitest';
import { canQueueFiles } from './index';

vi.mock('$lib/constants', () => ({ WEBUI_API_BASE_URL: '/api/v1' }));

const model = 'agent:rainy-workspace:codex:test';
const staged = {
	type: 'filesystem',
	status: 'uploaded',
	machine_id: 'rainy-workspace',
	session_id: null,
	path: '/staged/diagram.png',
	id: 'token',
	attachment_id: 'token'
};
const hand = { type: 'handwriting', status: 'uploaded' };

describe('Rainy attachment queue', () => {
	it('passes staged uploads and drawings for the running Codex model', () => {
		expect(canQueueFiles([staged], model, [model])).toBe(true);
		expect(canQueueFiles([hand, staged], model, [model])).toBe(true);
	});
	it('keeps incomplete uploads and session files local, including mixed batches', () => {
		for (const change of [
			{ status: 'uploading' },
			{ status: 'error' },
			{ id: 'other' },
			{ attachment_id: undefined },
			{ machine_id: 'elsewhere' },
			{ session_id: 'chat' },
			{ path: '' }
		]) {
			expect(canQueueFiles([hand, staged, { ...staged, ...change }], model, [model])).toBe(false);
		}
		expect(canQueueFiles([staged, { type: 'file' }], model, [model])).toBe(false);
	});
	it('requires the same single running workspace Codex model', () => {
		const other = 'agent:rainy-workspace:claude-code:test';
		expect(canQueueFiles([staged], other, [other])).toBe(false);
		expect(canQueueFiles([staged], undefined, [model])).toBe(false);
		expect(canQueueFiles([staged], model, [model, other])).toBe(false);
		expect(canQueueFiles([staged], model, [model + '-changed'])).toBe(false);
	});
	it('preserves existing non-filesystem routing', () => {
		expect(canQueueFiles([], undefined, [])).toBe(true);
		expect(canQueueFiles([hand], model, [model])).toBe(true);
		expect(canQueueFiles([{ type: 'file' }], 'other', ['other'])).toBe(true);
	});
});
