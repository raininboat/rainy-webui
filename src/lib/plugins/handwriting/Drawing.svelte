<script lang="ts">
	import './paper.css';
	import { useHandwriting } from './index';
	import { toast } from 'svelte-sonner';
	import Image from '$lib/components/common/Image.svelte';
	import { loadDrawing, saveToInbox, type Drawing } from './api';
	import { draw, copyDrawing } from './raster';

	export let file: Drawing;
	export let small = false;

	export let onRemove: (() => void) | undefined = undefined;
	export let annotate = false;
	const composer = useHandwriting();

	let blob: Blob | undefined;
	let src = '';
	$: format = blob?.type.split(';')[0] === 'image/webp' ? 'webp' : 'png';
	// The stock lightbox moves to document.body. Mark just our display URLs so
	// the same stylesheet follows them there. Save and copy use the original.
	$: preview = src + '#rainy-handwriting';
	let failed = false;
	let revision = 0;
	let working = false;

	function render(node: HTMLDivElement, source: Drawing) {
		const controller = new AbortController();
		let local = '';
		const current = ++revision;
		failed = false;
		src = '';
		blob = undefined;
		async function read() {
			if (source.draft) {
				const canvas = document.createElement('canvas');
				canvas.width = 1600;
				canvas.height = 1000;
				draw(canvas.getContext('2d')!, source.draft);
				return new Promise<Blob>((resolve, reject) =>
					canvas.toBlob((b) => (b ? resolve(b) : reject()))
				);
			}
			return loadDrawing(source.ink_id ?? '', controller.signal);
		}
		read()
			.then((data) => {
				if (controller.signal.aborted || revision !== current) return;
				blob = data;
				src = local = URL.createObjectURL(data);
			})
			.catch(() => {
				if (!controller.signal.aborted) failed = true;
			});
		return {
			destroy() {
				revision++;
				controller.abort();
				if (local) URL.revokeObjectURL(local);
			}
		};
	}
	async function save() {
		if (!file.ink_id || working) return;
		working = true;
		try {
			toast.success('已存入收件箱 · ' + (await saveToInbox(file.ink_id)));
		} catch (error) {
			toast.error(error instanceof Error ? error.message : '存入收件箱失败。');
		} finally {
			working = false;
		}
	}
	async function copy() {
		if (!blob || !$composer || working) return;
		working = true;
		const current = revision;
		const target = $composer;
		try {
			const value = await copyDrawing(blob);
			if (current === revision && target === $composer) target.open(value);
		} catch {
			toast.error('手写图无法打开，请重试。');
		} finally {
			working = false;
		}
	}
</script>

{#key file.draft || file.ink_id}
	<div class="drawing" class:small use:render={file}>
		{#if failed}
			<span>手写图不可用</span>
		{:else if !src}
			<span>手写图…</span>
		{:else if file.draft && $composer}
			<button
				type="button"
				on:click={() => $composer?.open(file)}
				title="继续书写"
				aria-label="继续书写"><img src={preview} alt="手写草稿" /></button
			>
		{:else}
			<Image
				src={preview}
				alt="手写提问"
				imageClassName={small ? 'w-20 rounded-lg' : 'max-h-80 max-w-full rounded-xl object-contain'}
			/>
			{#if !small}
				<div class="actions">
					<a href={src} download={'手写提问.' + format}>保存 {format === 'webp' ? 'WebP' : 'PNG'}</a
					>
					{#if annotate && $composer}
						<button type="button" disabled={working} on:click={copy}>复制并标注</button>
						<button type="button" disabled={working} on:click={save}>存入收件箱</button>
					{/if}
				</div>
			{/if}
		{/if}
		{#if onRemove}
			<button type="button" class="remove" on:click={onRemove} aria-label="移除手写图">×</button>
		{/if}
	</div>
{/key}

<style>
	.drawing {
		position: relative;
		max-width: 100%;
		width: fit-content;
		font-size: 12px;
	}
	.small {
		display: flex;
		align-items: center;
		min-height: 44px;
		border-radius: 9px;
		margin-right: 6px;
	}
	.small img {
		width: 80px;
		height: 50px;
		object-fit: contain;
		background: white;
		border: 1px solid #9995;
		border-radius: 9px;
	}
	.actions {
		display: flex;
		gap: 6px 14px;
		flex-wrap: wrap;
		justify-content: flex-end;
		padding: 4px 3px;
		opacity: 0.8;
	}
	.actions :is(button, a):hover {
		text-decoration: underline;
	}
	button {
		cursor: pointer;
	}
	.remove {
		position: absolute;
		right: -8px;
		top: -5px;
		border-radius: 50%;
		background: #52565e;
		color: white;
		font-size: 17px;
		width: 22px;
		height: 22px;
		line-height: 21px;
	}
</style>
