<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import { config, settings } from '$lib/stores';
	import { visualizationGrantUrl } from './codexVisualization';
	import type { OutputDisplayItem } from './structuredOutput';

	export let artifact: Extract<OutputDisplayItem, { type: 'codex_visualization' }>;
	export let chatId: string;
	export let messageId: string;
	export let allowEmbeds: boolean;

	const i18n = getContext<typeof import('$lib/i18n').default>('i18n');
	let mounted = false;
	let frame: HTMLIFrameElement | undefined;
	let frameHeight = 320;
	let source = '';
	let status: 'loading' | 'ready' | 'failed' = 'loading';
	let attempt: AbortController | undefined;
	let timeout: ReturnType<typeof setTimeout> | undefined;
	let fallback: AbortController | undefined;
	let fallbackExpiry: ReturnType<typeof setTimeout> | undefined;
	let fallbackLink = '';
	let fallbackFailed = false;

	$: title = artifact.title || $i18n.t('Visualization');
	$: origin = $config?.ui?.codex_visualization_origin ?? '';
	$: allowScripts = $settings?.iframeSandboxAllowScripts ?? true;
	$: available = artifact.status === 'completed' && !!origin && !!chatId && !!messageId;
	$: if (mounted) void load(available && allowEmbeds && allowScripts ? origin : '');

	async function requestGrant(previewOrigin: string, signal: AbortSignal) {
		const path = [chatId, messageId, artifact.artifactId].map(encodeURIComponent).join('/');
		const response = await fetch(`${WEBUI_API_BASE_URL}/codex-visualizations/${path}/grant`, {
			method: 'POST',
			headers: { Authorization: `Bearer ${localStorage.token}` },
			signal
		});
		if (!response.ok) throw new Error('The visualization grant was denied');
		const { url, expires_at } = await response.json();
		return {
			url: visualizationGrantUrl(url, previewOrigin, window.location.origin),
			expiresAt: typeof expires_at === 'number' ? expires_at * 1000 : Date.now()
		};
	}

	async function load(previewOrigin: string) {
		attempt?.abort();
		fallback?.abort();
		clearTimeout(timeout);
		clearTimeout(fallbackExpiry);
		source = '';
		fallbackLink = '';
		fallbackFailed = false;
		frameHeight = 320;
		status = 'loading';
		if (!previewOrigin) return;

		const controller = new AbortController();
		attempt = controller;
		timeout = setTimeout(fail, 12000);
		try {
			const { url } = await requestGrant(previewOrigin, controller.signal);
			if (!controller.signal.aborted) source = url;
		} catch {
			if (!controller.signal.aborted) fail();
		}
	}

	function fail() {
		attempt?.abort();
		clearTimeout(timeout);
		source = '';
		status = 'failed';
	}

	function receiveStatus(event: MessageEvent) {
		if (
			!frame?.contentWindow ||
			event.source !== frame.contentWindow ||
			event.origin !== 'null' ||
			event.data?.type !== 'codex-visualization-status'
		)
			return;

		if (event.data.status === 'error') fail();
		if (event.data.status === 'ready') {
			clearTimeout(timeout);
			status = 'ready';
			if (typeof event.data.height === 'number' && Number.isFinite(event.data.height)) {
				frameHeight = Math.min(720, Math.max(160, Math.ceil(event.data.height)));
			}
		}
	}

	async function openPreview() {
		const tab = window.open('about:blank', '_blank');
		if (tab) tab.opener = null;
		const controller = new AbortController();
		fallback = controller;
		fallbackLink = '';
		fallbackFailed = false;
		try {
			const { url, expiresAt } = await requestGrant(origin, controller.signal);
			if (tab && !tab.closed) tab.location.replace(url);
			else {
				fallbackLink = url;
				fallbackExpiry = setTimeout(() => (fallbackLink = ''), Math.max(0, expiresAt - Date.now()));
			}
		} catch {
			tab?.close();
			fallbackFailed = !controller.signal.aborted;
		} finally {
			fallback = undefined;
		}
	}

	onMount(() => {
		mounted = true;
		return () => {
			attempt?.abort();
			fallback?.abort();
			clearTimeout(timeout);
			clearTimeout(fallbackExpiry);
		};
	});
</script>

<svelte:window on:message={receiveStatus} />

<section
	class="my-1 min-w-0 {artifact.mode === 'wide' ? '' : 'max-w-2xl'}"
	aria-label={title}
	data-codex-visualization={artifact.artifactId}
>
	<div class="mb-0.5 text-xs font-medium">{title}</div>
	{#if allowEmbeds}
		{#if !available}
			<p role="status" class="text-xs text-base-500">{$i18n.t('Visualization unavailable.')}</p>
		{:else if !allowScripts}
			<p role="status" class="text-xs text-base-500">
				{$i18n.t('Interactive scripts are disabled in chat.')}
			</p>
		{:else}
			{#if source}
				<iframe
					bind:this={frame}
					src={source}
					{title}
					sandbox="allow-scripts"
					referrerpolicy="no-referrer"
					data-codex-visualization-frame
					class="block w-full border-0"
					style:height={`${frameHeight}px`}
					on:error={fail}
				></iframe>
			{/if}
			{#if status === 'loading'}
				<p role="status" class="text-xs text-base-500">{$i18n.t('Preparing visualization…')}</p>
			{:else if status === 'failed'}
				<p role="status" class="text-xs text-red-600 dark:text-red-400">
					{$i18n.t('Visualization could not start.')}
				</p>
			{/if}
		{/if}
		{#if available && (!allowScripts || status === 'failed')}
			<div class="mt-1 flex flex-wrap gap-3 text-xs">
				{#if allowScripts}
					<button type="button" class="underline" on:click={() => load(origin)}>
						{$i18n.t('Retry')}
					</button>
				{/if}
				{#if fallbackLink}
					<a href={fallbackLink} target="_blank" rel="noopener noreferrer" class="underline">
						{$i18n.t('Open in new tab')}
					</a>
				{:else}
					<button type="button" class="underline" disabled={!!fallback} on:click={openPreview}>
						{$i18n.t('Open in new tab')}
					</button>
				{/if}
			</div>
			{#if fallbackFailed}
				<p role="status" class="text-xs text-red-600 dark:text-red-400">
					{$i18n.t('Visualization unavailable.')}
				</p>
			{/if}
		{/if}
	{/if}
</section>
