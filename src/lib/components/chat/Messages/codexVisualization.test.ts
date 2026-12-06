import { describe, expect, it } from 'vitest';
import { visualizationGrantUrl } from './codexVisualization';
import {
	applyResponseStreamEvent,
	buildOutputDisplayItems,
	type OutputItem
} from './structuredOutput';

const previewOrigin = 'https://preview.example.test';
const chatOrigin = 'https://chat.example.test';
const grantPath = `/v/${'a'.repeat(43)}`;

describe('Codex visualization grants', () => {
	it('accepts the exact configured origin and artifact URL', () => {
		const url = `${previewOrigin}${grantPath}`;
		expect(visualizationGrantUrl(url, previewOrigin, chatOrigin)).toBe(url);
	});

	it('permits a distinct loopback origin for local validation', () => {
		const localPreview = 'http://127.0.0.1:17965';
		const url = `${localPreview}${grantPath}`;
		expect(visualizationGrantUrl(url, localPreview, 'http://127.0.0.1:17964')).toBe(url);
	});

	it.each([
		[`${chatOrigin}${grantPath}`, chatOrigin],
		[`https://untrusted.example.test${grantPath}`, previewOrigin],
		[`http://preview.example.test${grantPath}`, 'http://preview.example.test'],
		[`https://name:password@preview.example.test${grantPath}`, previewOrigin],
		[`${previewOrigin}/files/token`, previewOrigin],
		[`${previewOrigin}${grantPath}?redirect=elsewhere`, previewOrigin]
	])('rejects %s', (url, origin) => {
		expect(() => visualizationGrantUrl(url, origin, chatOrigin)).toThrow();
	});
});

describe('Codex visualization output', () => {
	const message = (id: string, text: string): OutputItem => ({
		type: 'message',
		id,
		content: [{ type: 'output_text', text }]
	});

	it('preserves visualization placement in streamed and restored messages', () => {
		const before = message('before', 'Before');
		const after = message('after', 'After');
		const preview = {
			type: 'codex_visualization',
			id: 'artifact',
			status: 'completed',
			mode: 'wide'
		};
		const output = applyResponseStreamEvent([before, after], {
			type: 'response.output_item.added',
			output_index: 1,
			item: preview
		});
		const display = buildOutputDisplayItems(output);
		expect(display.map((item) => item.id)).toEqual([
			'before',
			'codex-visualization:artifact',
			'after'
		]);
		expect(display[1]).toMatchObject({ artifactId: 'artifact', status: 'completed', mode: 'wide' });
		expect(buildOutputDisplayItems(JSON.parse(JSON.stringify(output)))).toEqual(display);
	});

	it('preserves unavailable state for an unregistered artifact', () => {
		expect(
			buildOutputDisplayItems([
				{ type: 'codex_visualization', id: 'artifact', status: 'unavailable', title: 'Growth' }
			])[0]
		).toMatchObject({ artifactId: 'artifact', status: 'unavailable', title: 'Growth' });
	});
});
