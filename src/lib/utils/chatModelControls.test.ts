import { describe, expect, it } from 'vitest';
import { getChatModelControls } from './chatModelControls';

describe('chat model controls', () => {
	it('uses each chat’s effort while preserving account controls', () => {
		const account = {
			codex: { reasoning_effort: 'medium', service_tier: 'fast' },
			other: { style: 'short' }
		};
		const chatA = { codex: { reasoning_effort: 'high', service_tier: 'standard' } };
		const chatB = { codex: { reasoning_effort: 'low' } };

		expect(getChatModelControls(account, chatA)).toEqual({
			codex: { reasoning_effort: 'high', service_tier: 'fast' },
			other: { style: 'short' }
		});
		expect(getChatModelControls(account, chatB).codex).toEqual({
			reasoning_effort: 'low',
			service_tier: 'fast'
		});
		expect(account.codex.reasoning_effort).toBe('medium');
		expect(chatA.codex.service_tier).toBe('standard');
	});

	it('leaves an unset effort to the model without losing other choices', () => {
		expect(
			getChatModelControls(
				{
					codex: { reasoning_effort: 'high', service_tier: 'fast' },
					legacy: { reasoning_effort: 'low' }
				},
				{ codex: { reasoning_effort: '' }, other: { reasoning_effort: 'medium' } }
			)
		).toEqual({ codex: { service_tier: 'fast' }, other: { reasoning_effort: 'medium' } });
	});

	it('extracts only chat-scoped options for persistence', () => {
		expect(
			getChatModelControls(undefined, {
				codex: { reasoning_effort: 'high', service_tier: 'fast' },
				other: { style: 'short' }
			})
		).toEqual({ codex: { reasoning_effort: 'high' } });
	});
});
