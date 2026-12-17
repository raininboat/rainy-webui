<script lang="ts">
	import PageEdit from '$lib/components/icons/PageEdit.svelte';
	import { useHandwriting } from './index';
	export let close: () => void;
	const composer = useHandwriting();
</script>

{#if $composer}
	<button
		role="menuitem"
		type="button"
		class="flex w-full gap-2 items-center min-h-8 px-2 text-[0.8125rem] font-normal select-none cursor-pointer hover:bg-base-50/40 dark:hover:bg-base-800/40 rounded-xl text-start"
		on:click={() => {
			close();
			$composer?.open();
		}}
	>
		<PageEdit /> 手写 / 画图
	</button>
{/if}
