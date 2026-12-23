<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { getAccessToken } from '$lib/stores/session';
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

	const i18n = getContext<typeof import('$lib/i18n').default>('i18n');
	let mounted = false;
	let request: AbortController | undefined;
	let args: VisualizationArguments | null = null;
	let failure: 'unavailable' | 'snapshot' | null = null;

	$: coordinates = [chatId, messageId, artifactId].map(encodeURIComponent).join('/');
	$: if (mounted) void load(allowEmbeds && available && chatId && messageId ? coordinates : '');

	async function load(path: string) {
		request?.abort();
		args = null;
		failure = null;
		if (!path) return;
		const controller = new AbortController();
		request = controller;
		try {
			const token = getAccessToken();
			const response = await fetch(`${WEBUI_API_BASE_URL}/codex-visualizations/${path}`, {
				headers: { Accept: 'application/json', ...(token && { Authorization: `Bearer ${token}` }) },
				signal: controller.signal
			});
			if (!response.ok) {
				if (!controller.signal.aborted)
					failure = response.status === 410 ? 'snapshot' : 'unavailable';
				return;
			}
			const payload = await response.json();
			const parsed = parseVisualizationArguments(payload);
			if (!parsed) throw new Error('Visualization arguments are incomplete or invalid.');
			if (!controller.signal.aborted) args = parsed;
		} catch {
			if (!controller.signal.aborted) failure = 'unavailable';
		}
	}

	onMount(() => {
		mounted = true;
		return () => request?.abort();
	});
</script>

<div
	class="my-1 min-w-0 {mode === 'wide' ? 'w-full' : 'max-w-2xl'}"
	data-codex-visualization={artifactId}
>
	{#if args}
		<VisualizationToolCall artifact={args} {chatId} {messageId} {allowEmbeds} messageDone />
	{:else}
		<div class="mb-0.5 text-xs font-medium">{title || $i18n.t('Visualization')}</div>
		{#if allowEmbeds}
			<p role="status" class="text-xs text-base-500">
				{#if failure === 'snapshot'}
					{$i18n.t('The saved visualization is unavailable. Generate it again.')}
				{:else if !available || failure}
					{$i18n.t('Visualization unavailable.')}
				{:else}
					{$i18n.t('Preparing visualization…')}
				{/if}
			</p>
		{/if}
	{/if}

	{#if allowEmbeds && available}
		<div class="mt-1 flex flex-wrap gap-3 text-xs">
			{#if failure}
				<button type="button" class="underline" on:click={() => load(coordinates)}
					>{$i18n.t('Retry')}</button
				>
			{/if}
			<a
				href={`${base}/c/${encodeURIComponent(chatId)}?message=${encodeURIComponent(messageId)}`}
				target="_blank"
				rel="noopener noreferrer"
				class="underline">{$i18n.t('Open in new tab')}</a
			>
		</div>
	{/if}
</div>
