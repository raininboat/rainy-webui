import { describe, expect, it } from 'vitest';
import {
	applyResponseStreamEvent,
	buildOutputDisplayItems,
	type OutputItem
} from './structuredOutput';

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
