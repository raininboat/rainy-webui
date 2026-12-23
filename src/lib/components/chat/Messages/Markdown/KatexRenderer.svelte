<script lang="ts" context="module">
	import type { renderToString as katexRenderToString } from 'katex';

	// Module-level singleton: load katex once, share across all KatexRenderer instances
	let katexRenderer: Promise<typeof katexRenderToString | null> | undefined;

	function getKatexRenderer() {
		return (katexRenderer ??= Promise.all([
			import('katex').then(async (katex) => {
				await import('katex/contrib/mhchem');
				return katex.renderToString;
			}),
			import('katex/dist/katex.min.css')
		])
			.then(([render]) => render)
			.catch((error) => {
				console.warn('Unable to load KaTeX', error);
				return null;
			}));
	}
</script>

<script lang="ts">
	import { onMount, getContext } from 'svelte';
	import { copyToClipboard } from '$lib/utils';
	import { notifyModuleFailure } from '$lib/utils/moduleLoading';
	import { toast } from 'svelte-sonner';

	const i18n = getContext('i18n');

	export let content: string;
	export let displayMode: boolean = false;

	let renderToString: typeof katexRenderToString | null = null;

	onMount(() => {
		let mounted = true;
		void getKatexRenderer().then((renderer) => {
			if (!mounted) return;
			if (renderer) {
				renderToString = renderer;
			} else {
				notifyModuleFailure('katex', $i18n.t('Math rendering failed to load. Refresh this page.'));
			}
		});
		return () => {
			mounted = false;
		};
	});

	// Cache rendered HTML — only re-compute when content, displayMode, or renderToString changes,
	// not on every parent re-render during streaming
	let renderedHTML: string = '';
	$: if (renderToString) {
		try {
			renderedHTML = renderToString(content, { displayMode, throwOnError: false });
		} catch {
			// throwOnError only suppresses ParseError; RangeError on deep nesting escapes, so escape the fallback (never {@html} raw source)
			renderedHTML = content
				.replaceAll('&', '&amp;')
				.replaceAll('<', '&lt;')
				.replaceAll('>', '&gt;');
		}
	}
</script>

<svelte:element
	this={displayMode ? 'div' : 'span'}
	role="button"
	tabindex="0"
	class="cursor-pointer"
	class:whitespace-pre-wrap={!renderToString}
	on:click={() => {
		copyToClipboard(content);
		toast.success($i18n.t('Copied to clipboard'));
	}}
	on:keydown={(event) => {
		if (event.key === 'Enter' || event.key === ' ') {
			event.preventDefault();
			copyToClipboard(content);
			toast.success($i18n.t('Copied to clipboard'));
		}
	}}
>
	{#if renderToString && renderedHTML}
		{@html renderedHTML}
	{:else}
		{content}
	{/if}
</svelte:element>
