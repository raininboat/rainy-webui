<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { base } from '$app/paths';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import {
		parseVisualizationArguments,
		type VisualizationArguments
	} from '$lib/utils/visualizations/arguments';
	import VisualizationToolCall from './VisualizationToolCall.svelte';

	export let chatId: string;
	export let messageId: string;
	export let artifactId: string;
	export let title = '';
	export let mode: 'wide' | undefined = undefined;
	export let available = true;
	export let allowEmbeds = true;
	export let standalone = false;

	const i18n = getContext<typeof import('$lib/i18n').default>('i18n');
	let mounted = false;
	let request: AbortController | undefined;
	let args: VisualizationArguments | null = null;
	let failed = false;

	$: coordinates = [chatId, messageId, artifactId].map(encodeURIComponent).join('/');
	$: if (mounted) void load(allowEmbeds && available && chatId && messageId ? coordinates : '');

	async function load(path: string) {
		request?.abort();
		args = null;
		failed = false;
		if (!path) return;
		const controller = new AbortController();
		request = controller;
		try {
			const response = await fetch(`${WEBUI_API_BASE_URL}/codex-visualizations/${path}`, {
				headers: { Accept: 'application/json', Authorization: `Bearer ${localStorage.token}` },
				signal: controller.signal
			});
			if (!response.ok) throw new Error('Visualization unavailable.');
			const payload = await response.json();
			const parsed = parseVisualizationArguments(payload);
			if (!parsed) throw new Error('Visualization arguments are incomplete or invalid.');
			if (!controller.signal.aborted) args = parsed;
		} catch {
			if (!controller.signal.aborted) failed = true;
		}
	}

	onMount(() => {
		mounted = true;
		return () => request?.abort();
	});
</script>

<div
	class="my-1 min-w-0 {standalone || mode === 'wide' ? 'w-full' : 'max-w-2xl'}"
	data-codex-visualization={artifactId}
>
	{#if args}
		<VisualizationToolCall artifact={args} {chatId} {messageId} {allowEmbeds} messageDone />
	{:else}
		<div class="mb-0.5 text-xs font-medium">{title || $i18n.t('Visualization')}</div>
		{#if allowEmbeds}
			<p role="status" class="text-xs text-base-500">
				{!available || failed
					? $i18n.t('Visualization unavailable.')
					: $i18n.t('Preparing visualization…')}
			</p>
		{/if}
	{/if}

	{#if allowEmbeds && available}
		<div class="mt-1 flex flex-wrap gap-3 text-xs">
			{#if failed}
				<button type="button" class="underline" on:click={() => load(coordinates)}
					>{$i18n.t('Retry')}</button
				>
			{/if}
			{#if !standalone}
				<a
					href={`${base}/visualization/${coordinates}`}
					target="_blank"
					rel="noopener noreferrer"
					class="underline">{$i18n.t('Open in new tab')}</a
				>
			{/if}
		</div>
	{/if}
</div>
