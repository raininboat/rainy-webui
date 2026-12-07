<script lang="ts">
	import { getContext } from 'svelte';
	import { base } from '$app/paths';
	import { page } from '$app/stores';
	import CodexVisualization from '$lib/components/chat/Messages/CodexVisualization.svelte';

	const i18n = getContext<typeof import('$lib/i18n').default>('i18n');
</script>

<svelte:head>
	<title>{$i18n.t('Visualization')}</title>
</svelte:head>

<div class="w-full min-w-0 flex-1 overflow-auto">
	<div class="mx-auto max-w-5xl px-4 py-5">
		<a href={`${base}/c/${encodeURIComponent($page.params.chatId)}`} class="text-xs underline">
			{$i18n.t('Back')}
		</a>
		{#key $page.url.pathname}
			<CodexVisualization
				chatId={$page.params.chatId}
				messageId={$page.params.messageId}
				artifactId={$page.params.artifactId}
				standalone
			/>
		{/key}
	</div>
</div>
