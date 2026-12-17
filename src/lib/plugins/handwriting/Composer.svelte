<script lang="ts">
	import { onDestroy, tick } from 'svelte';
	import { v4 as uuid } from 'uuid';
	import { toast } from 'svelte-sonner';
	import { user, config } from '$lib/stores';
	import { canDraw, type Drawing } from './api';
	import { useHandwriting } from './index';
	import Editor from './Editor.svelte';

	export let files: any[];
	export let active = false;
	export let chatId: string;
	export let machine: string | null;
	export let models: string[];
	export let temporary: boolean;
	export let enabled: boolean;
	export let send: () => void;

	const composer = useHandwriting();
	let local: Drawing | null = null;
	let scope = '';
	$: allowed = !!($user?.id && enabled && canDraw(temporary, models, machine));
	$: scope = JSON.stringify([chatId, $user?.id, models, machine, temporary]);
	$: connect(allowed, scope, $user?.id);
	function connect(ok: boolean, _scope: string, owner: string | undefined) {
		active = false;
		local = null;
		$composer = ok && owner ? { open, owner } : null;
	}
	onDestroy(() => {
		$composer = null;
	});

	function open(source?: Drawing | string) {
		if (!allowed || !$user || active) return;
		const edit = typeof source === 'object' && source.draft ? source : null;
		if (edit && (!edit.itemId || !files.some((f) => f.itemId === edit.itemId))) return;
		const max = $config?.file?.max_count;
		if (!edit && max != null && files.length >= max) {
			toast.error('已达到单条消息的附件上限。');
			return;
		}
		if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
		const itemId = uuid();
		local = edit ?? {
			type: 'handwriting',
			itemId,
			name: '手写-' + itemId.slice(0, 8) + '.webp',
			owner: $user.id
		};
		active = true;
		if (typeof source === 'string') change(source);
	}
	function change(value: string) {
		if (!local || !active || local.owner !== $user?.id) return;
		const index = files.findIndex((f) => f.itemId === local?.itemId);
		local = { ...local, draft: value };
		if (!value) {
			if (index !== -1) files = files.filter((_, i) => i !== index);
		} else if (index < 0) files = [...files, local];
		else files = files.map((file, i) => (i === index ? local : file));
	}
	async function done(submit: boolean) {
		const current = scope;
		active = false;
		local = null;
		await tick();
		if (submit && current === scope) send();
	}
</script>

{#if active && local}
	<Editor value={local.draft ?? ''} onChange={change} onDone={done} />
{/if}
