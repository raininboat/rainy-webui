<script lang="ts">
	import './paper.css';
	import { onMount } from 'svelte';
	import { colors, initial, mount } from './ink';

	export let value: string;
	export let onChange: (ink: string) => void;
	export let onDone: (send: boolean) => void;

	let home: HTMLDivElement,
		board: HTMLDivElement,
		room: HTMLDialogElement,
		canvas: HTMLCanvasElement;
	let editor: ReturnType<typeof mount> | undefined;
	let state = initial;
	let full = false;
	let error = '';

	const actions = [
		['bold', '加粗', 'M4 6h16M4 15h16M4 17h16M4 19h16'],
		['erase', '橡皮', 'M3 13 14 2l8 8-11 11H9l-6-6zM8 8l8 8M10 21h11'],
		['undo', '撤销', 'M4 10h11a5 5 0 0 1 0 10h-4M9 5l-5 5 5 5'],
		['redo', '重做', 'M20 10H9a5 5 0 0 0 0 10h4M15 5l5 5-5 5'],
		['clear', '清空画布，可撤销', 'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7']
	];
	function toggle() {
		if (editor?.busy()) return;
		if (room.open) {
			room.close();
			return;
		}
		room.appendChild(board);
		room.showModal();
		full = true;
		canvas.focus({ preventScroll: true });
	}
	function restore() {
		if (!home) return;
		home.appendChild(board);
		full = false;
	}
	function finish(send: boolean) {
		if (editor?.busy()) return;
		const ink = editor?.flush();
		if (send && !ink) return;
		if (room.open) {
			room.close();
			restore();
		}
		onDone(send);
	}
	function shortcut(e: KeyboardEvent) {
		if (!full && e.key === 'Escape') {
			e.preventDefault();
			e.stopPropagation();
			finish(false);
		}
		if ((e.ctrlKey || e.metaKey) && ['z', 'y'].includes(e.key.toLowerCase())) {
			e.preventDefault();
			e.stopPropagation();
			editor?.command(e.shiftKey || e.key.toLowerCase() === 'y' ? 'redo' : 'undo');
		}
	}
	onMount(() => {
		try {
			editor = mount(canvas, value, onChange, (s) => (state = s));
		} catch {
			error = '无法打开画布，请返回输入框。已有内容会保留。';
		}
		const flush = () => editor?.flush();
		document.addEventListener('visibilitychange', flush);
		window.addEventListener('pagehide', flush);
		board.addEventListener('keydown', shortcut);
		return () => {
			document.removeEventListener('visibilitychange', flush);
			window.removeEventListener('pagehide', flush);
			board.removeEventListener('keydown', shortcut);
			editor?.destroy();
			if (room?.open) room.close();
		};
	});
</script>

<div class="paper-host" bind:this={home}>
	<div class="board" class:full bind:this={board} role="group" aria-label="手写提问">
		<div class="tools">
			<div class="cluster">
				{#each colors as color, i}
					<button
						type="button"
						aria-label={['墨黑', '朱红', '蓝色'][i]}
						aria-pressed={!state.erase && state.color === i}
						on:click={() => editor?.command(String(i))}
						><i class="rainy-ink-swatch" style:background={color}></i></button
					>
				{/each}
			</div>
			<div class="cluster">
				{#each actions as [command, label, path]}
					<button
						type="button"
						aria-label={label}
						title={label}
						aria-pressed={command === 'bold'
							? state.bold
							: command === 'erase'
								? state.erase
								: undefined}
						disabled={(command === 'undo' && !state.undo) ||
							(command === 'redo' && !state.redo) ||
							(command === 'clear' && !state.ink)}
						on:click={() => editor?.command(command)}
					>
						<svg viewBox="0 0 24 24" aria-hidden="true"><path d={path} /></svg>
					</button>
				{/each}
			</div>
			<div class="cluster zoom">
				<button
					type="button"
					aria-label="缩小"
					disabled={state.zoom <= 1}
					on:click={() => editor?.command('minus')}>−</button
				>
				<button type="button" aria-label="还原画布" on:click={() => editor?.command('fit')}
					>{Math.round(state.zoom * 100)}%</button
				>
				<button
					type="button"
					aria-label="放大"
					disabled={state.zoom >= 4}
					on:click={() => editor?.command('plus')}>＋</button
				>
			</div>
			<button type="button" aria-pressed={state.penOnly} on:click={() => editor?.command('pen')}
				>仅触控笔</button
			>
			<button type="button" class="expand" on:click={toggle}>
				<svg viewBox="0 0 24 24" aria-hidden="true"
					><path
						d={full
							? 'M9 3v6H3m12-6v6h6M9 21v-6H3m12 6v-6h6'
							: 'M3 9V3h6M15 3h6v6M3 15v6h6m6 0h6v-6'}
					/></svg
				>{full ? '半屏' : '全屏'}
			</button>
		</div>
		<div class="stage">
			<canvas
				bind:this={canvas}
				width="1600"
				height="1000"
				tabindex="-1"
				class="rainy-ink-paper"
				aria-label="手写画布"
				class:erasing={state.erase}
			></canvas>
		</div>
		<div class="foot">
			<span role="status"
				>{error ||
					(state.erase
						? '局部擦除 · 点颜色切回画笔'
						: state.penOnly
							? '用笔书写，双指缩放或移动'
							: '可用笔、手指或鼠标书写')}</span
			>
			<button type="button" on:click={() => finish(false)}>{state.ink ? '完成' : '返回文字'}</button
			>
			<button type="button" class="send" disabled={!state.ink} on:click={() => finish(true)}
				>发送</button
			>
		</div>
	</div>
</div>
<dialog
	bind:this={room}
	aria-label="全屏手写"
	on:cancel={(e) => {
		if (editor?.busy()) e.preventDefault();
	}}
	on:close={restore}
></dialog>

<style>
	.paper-host {
		padding: 8px 10px 6px;
		min-width: 0;
	}
	.board {
		display: flex;
		flex-direction: column;
		gap: 7px;
		min-width: 0;
		user-select: none;
		-webkit-user-select: none;
		-webkit-touch-callout: none;
		direction: ltr;
		color: var(--color-base-800, #24282e);
	}
	:global(.dark) .board {
		color: var(--color-base-100, #eee);
	}
	.tools,
	.cluster,
	.foot,
	button {
		display: flex;
		align-items: center;
	}
	.tools {
		flex-wrap: wrap;
		gap: 3px 6px;
	}
	button {
		font-size: 13px;
		min-width: 36px;
		height: 37px;
		justify-content: center;
		gap: 4px;
		padding: 0 7px;
		border-radius: 10px;
		touch-action: manipulation;
		white-space: nowrap;
		cursor: pointer;
		line-height: 1.15;
	}
	button:disabled {
		opacity: 0.32;
		cursor: default;
	}
	button:focus-visible {
		outline: 2px solid #2689ce;
	}
	button:hover:not(:disabled),
	.zoom {
		background: color-mix(in srgb, currentColor 6%, transparent);
	}
	button[aria-pressed='true'] {
		background: #d9ebff;
		color: #144a83;
	}
	:global(.dark) button[aria-pressed='true'] {
		background: #25466b;
		color: #eef6ff;
	}
	button i {
		display: block;
		width: 17px;
		height: 17px;
		border-radius: 50%;
		box-shadow:
			0 0 0 1.5px white,
			0 0 0 2.5px #97a3b566;
	}
	button[aria-pressed='true'] i {
		box-shadow:
			0 0 0 2px white,
			0 0 0 4px #4990cb;
	}
	svg {
		height: 18px;
		width: 18px;
		stroke: currentColor;
		stroke-width: 1.85;
		fill: none;
		stroke-linecap: round;
		stroke-linejoin: round;
		pointer-events: none;
	}
	.zoom {
		border-radius: 10px;
	}
	.zoom button {
		font-size: 16px;
		padding: 0 3px;
		min-width: 32px;
	}
	.zoom button:nth-child(2) {
		min-width: 44px;
		font-size: 12px;
		font-variant-numeric: tabular-nums;
	}
	.expand {
		margin-left: auto;
	}
	.stage {
		display: grid;
		place-items: center;
		min-width: 0;
		grid-template-columns: minmax(0, 1fr);
		grid-template-rows: minmax(0, 1fr);
		background: #8494a316;
		border-radius: 12px;
		overflow: hidden;
		padding: 1px;
	}
	canvas {
		touch-action: none;
		display: block;
		width: min(100%, 38.4rem, 72dvh);
		height: auto;
		aspect-ratio: 8/5;
		box-shadow: 0 0 0 1px #8897a647;
		border-radius: 9px;
		background: #fff radial-gradient(#d2dce6 1px, transparent 1px);
		cursor: crosshair;
		outline: none;
	}
	canvas.erasing {
		cursor: cell;
	}
	.foot {
		gap: 5px;
	}
	.foot span {
		margin-right: auto;
		font-size: 12px;
		opacity: 0.8;
		line-height: 1.35;
	}
	.foot button {
		font-weight: 500;
		padding: 0 14px;
		background: color-mix(in srgb, currentColor 7%, transparent);
		border-radius: 19px;
	}
	.foot .send {
		color: white;
		background: #1766b5;
	}
	.foot .send:hover:not(:disabled) {
		background: #13518e;
	}
	dialog {
		margin: 0;
		border: 0;
		max-width: none;
		max-height: none;
		width: 100%;
		height: 100dvh;
		background: var(--color-base-0, #fff);
		padding: max(0.55rem, env(safe-area-inset-top)) max(0.8rem, env(safe-area-inset-right))
			max(0.55rem, env(safe-area-inset-bottom)) max(0.8rem, env(safe-area-inset-left));
		overscroll-behavior: contain;
	}
	:global(.dark) dialog {
		background: var(--color-base-900, #191919);
	}
	.full {
		height: 100%;
		margin: 0 auto;
	}
	.full .stage {
		flex: 1;
		min-height: 6rem;
		container-type: size;
	}
	.full canvas {
		width: min(100%, 160cqh);
	}
	@media (max-width: 540px) {
		.tools {
			gap: 3px;
		}
		button {
			min-width: 33px;
			padding: 0 5px;
		}
		.foot button {
			padding: 0 11px;
		}
	}
</style>
