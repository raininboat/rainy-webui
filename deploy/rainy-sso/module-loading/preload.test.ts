import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const base = 'https://chat.test/_app/immutable-123456789abc/';
const css = './assets/math.css';
const chunk = './chunks/math.js';
const from = base + 'chunk.js';
const source = readFileSync(new URL('./preload.js', import.meta.url), 'utf8')
	.replace('__STATIC_DEPENDENCIES__', JSON.stringify({ 'chunks/math.js': [] }))
	.replace('__RELEASE__', '123456789abc')
	.replace('__AUTH_MODULE__', 'nodes/auth.js')
	.replace('__BUILD_VERSION__', '"old"')
	.replace('await import(url.href)', 'await importModule(url.href)');

// Model browser link events and Resource Timing here. The isolated Firefox
// acceptance also exercises the generated loader with real native imports.
function fixture({ statuses = [], online = true }: { statuses?: number[]; online?: boolean } = {}) {
	type Link = ReturnType<typeof createLink>;
	const createLink = () => ({
		href: '',
		relList: { supports: () => true },
		remove: vi.fn(),
		onload: () => {},
		onerror: () => {}
	});
	const links: Link[] = [];
	const timings: object[] = [];
	const window = {} as {
		rainyImport: (run: () => Promise<unknown>, files: string[], base: string) => Promise<unknown>;
		rainyWarmCode: (run: () => Promise<unknown>) => Promise<unknown>;
		rainyStart: (
			hints: string[],
			entries: string[],
			start: (modules: unknown[]) => void
		) => Promise<void>;
	};
	const location = new URL('https://chat.test/');
	const fetch = vi.fn(async (_url: string) => ({
		ok: true,
		json: async () => ({ version: 'new' })
	}));
	const importModule = vi.fn(async (_url: string): Promise<unknown> => ({}));
	const appendChild = (link: Link) => {
		links.push(link);
		const status = statuses.shift() ?? 200;
		timings.push({ name: link.href, startTime: 5, responseStatus: status });
		queueMicrotask(() => (status === 200 ? link.onload() : link.onerror()));
	};

	runInNewContext(source, {
		window,
		URL,
		location,
		fetch,
		importModule,
		AbortController,
		setTimeout,
		clearTimeout,
		navigator: { onLine: online },
		performance: { now: () => 5, getEntriesByType: () => timings.slice(), measure: vi.fn() },
		document: {
			createElement: createLink,
			querySelector: () => null,
			addEventListener: vi.fn(),
			head: { appendChild }
		}
	});

	// The fixture's thunk returns a known export shape without a real request.
	// Vite's thunks carry the literal URL in their generated source.
	const run = vi.fn(async () => ({ render: true }));
	run.toString = () => `() => import("${chunk}")`;
	return { window, links, importModule, fetch, run };
}

describe('Rainy release module loader', () => {
	beforeEach(() => {
		vi.useFakeTimers();
	});
	afterEach(() => {
		vi.useRealTimers();
	});

	it('removes a failed CSS tag and shares one retry across concurrent callers', async () => {
		const { window, links } = fixture({ statuses: [503] });
		const load = () => window.rainyImport(async () => {}, [css], from);
		const result = Promise.all([load(), load()]);
		await vi.runAllTimersAsync();
		await result;
		await load();
		expect(links.map((link) => link.href)).toEqual([base + css.slice(2), base + css.slice(2)]);
		expect(links[0].remove).toHaveBeenCalledOnce();
		expect(links[1].remove).not.toHaveBeenCalled();
	});

	it('waits for actual demand after an optional JS hint fails', async () => {
		const { window, links, importModule, run } = fixture({ statuses: [503] });
		const load = () => window.rainyImport(run, [chunk], from);
		const warm = window.rainyWarmCode(load);
		await vi.runAllTimersAsync();
		await warm;
		expect(links).toHaveLength(1);
		expect(importModule).not.toHaveBeenCalled();
		const result = load();
		await vi.runAllTimersAsync();
		await expect(result).resolves.toEqual({ render: true });
		expect(importModule.mock.calls).toEqual([[base + chunk.slice(2)]]);
	});

	it('recovers a failed startup JS hint through the entry import', async () => {
		const { window, links, importModule } = fixture({ statuses: [503] });
		const url = base + chunk.slice(2);
		const start = vi.fn();
		const result = window.rainyStart([url], [url], start);
		await vi.runAllTimersAsync();
		await result;
		expect(links).toHaveLength(1);
		expect(importModule.mock.calls).toEqual([[url]]);
		expect(start).toHaveBeenCalledWith([{}]);
	});

	it('shares one native retry and returns the original thunk result', async () => {
		const { window, importModule, run } = fixture();
		importModule.mockRejectedValueOnce(new TypeError('Importing a module script failed.'));
		const load = () => window.rainyImport(run, [], from);
		const result = Promise.all([load(), load()]);
		await vi.runAllTimersAsync();
		await expect(result).resolves.toEqual([{ render: true }, { render: true }]);
		expect(importModule.mock.calls).toEqual([[base + chunk.slice(2)], [base + chunk.slice(2)]]);
	});

	it('keeps a pending native import shared past the soft timeout', async () => {
		const { window, importModule, run } = fixture();
		let settle!: () => void;
		importModule.mockImplementationOnce(
			() =>
				new Promise<void>((resolve) => {
					settle = resolve;
				})
		);
		const load = () => window.rainyImport(run, [], from);
		const first = load();
		await vi.advanceTimersByTimeAsync(16000);
		const second = load();
		await vi.advanceTimersByTimeAsync(16000);
		expect(importModule).toHaveBeenCalledOnce();
		settle();
		await expect(Promise.all([first, second])).resolves.toEqual([
			{ render: true },
			{ render: true }
		]);
	});

	it('propagates an evaluation failure without retrying', async () => {
		const { window, importModule, run } = fixture();
		const error = new TypeError('Evaluation failed');
		importModule.mockRejectedValueOnce(error);
		await expect(window.rainyImport(run, [], from)).rejects.toBe(error);
		expect(importModule).toHaveBeenCalledOnce();
		expect(run).not.toHaveBeenCalled();
	});

	it.each([
		{ status: 429, online: true },
		{ status: 503, online: false }
	])('stops after HTTP $status when online is $online', async ({ status, online }) => {
		const { window, fetch, links } = fixture({ statuses: [status], online });
		const result = expect(window.rainyImport(async () => {}, [css], from)).rejects.toMatchObject({
			message: expect.stringContaining(String(status))
		});
		await vi.runAllTimersAsync();
		await result;
		expect(links).toHaveLength(1);
		expect(fetch).not.toHaveBeenCalled();
	});

	it('checks the current release before reporting a missing asset', async () => {
		const { window, fetch, links } = fixture({ statuses: [404] });
		const result = expect(window.rainyImport(async () => {}, [css], from)).rejects.toMatchObject({
			updated: true
		});
		await vi.runAllTimersAsync();
		await result;
		expect(fetch).toHaveBeenCalledOnce();
		expect(fetch.mock.calls[0][0]).toBe('/_app/version.json');
		expect(links).toHaveLength(1);
	});
});
