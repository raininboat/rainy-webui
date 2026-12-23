<script lang="ts">
	import { getAccessToken } from '$lib/stores/session';
	import { getContext, tick, type Snippet } from 'svelte';
	import { mobile, settings, user, type Model } from '$lib/stores';
	import Controls from '../Controls/Controls.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import Dropdown from '$lib/components/common/Dropdown.svelte';
	import DropdownMenu from '$lib/components/common/DropdownMenu.svelte';
	import DropdownSub from '$lib/components/common/DropdownSub.svelte';
	import ModelControlSlider from './ModelControlSlider.svelte';
	import type { ModelControl } from '$lib/apis';
	import { updateUserSettings } from '$lib/apis/users';
	import { toast } from 'svelte-sonner';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import ChevronLeft from '$lib/components/icons/ChevronLeft.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Knobs from '$lib/components/icons/Knobs.svelte';
	import { localizeModelControls, resolveLocalizedModelName } from '$lib/utils/localizedContent';
	import { getChatModelControls } from '$lib/utils/chatModelControls';
	import { getChatContext } from '$lib/components/chat/context';

	const { models } = getChatContext();

	const i18n: any = getContext('i18n');
	export let selectedModels: string[] = [];
	export let chatFiles: any[] = [];
	export let params: Record<string, any> = {};
	export let onParamChange: (key: string, value: unknown) => Promise<void> | void = () => {};

	export let modelPicker: Snippet<[boolean]> | undefined = undefined;
	export let openModelPicker: () => Promise<void> | void = () => {};
	let controlsOpen = false;
	$: controlsAllowed = $user?.role === 'admin' || ($user?.permissions?.chat?.controls ?? true);
	let saving = false;
	$: accountModelControls = $settings?.params?.model_controls ?? {};
	$: modelControls = getChatModelControls(accountModelControls, params.model_controls);
	let active: {
		model: Model;
		key: string;
		control: ModelControl;
		trigger: HTMLButtonElement;
	} | null = null;
	const back = async () => {
		const trigger = active?.trigger;
		active = null;
		await tick();
		if (trigger) document.getElementById(trigger.id)?.focus();
	};
	$: available = selectedModels
		.map((id) => ($models ?? []).find((model) => model.id === id))
		.filter(
			(model): model is Model =>
				!!model &&
				!('owner_id' in model && model.owner_id) &&
				!('pipe' in model && model.pipe) &&
				Object.keys(model.info?.params?.model_controls ?? {}).length > 0
		);
	let quickControlsOpen = false;
	let quickTrigger: HTMLButtonElement;
	let quickPanel: HTMLDivElement;
	$: quickModel = selectedModels.length === 1 ? available[0] : undefined;
	$: quickControls = quickModel ? localizeModelControls(quickModel, $i18n.language) : {};
	$: effort = quickControls.reasoning_effort;
	$: hasEffort = Object.keys(effort?.options ?? {}).length >= 2;
	$: storedEffort = quickModel ? (modelControls[quickModel.id]?.reasoning_effort ?? '') : '';
	$: effortValue = Object.hasOwn(effort?.options ?? {}, storedEffort) ? storedEffort : '';
	$: effortLabel = hasEffort ? effort.options[effortValue || effort.default || '']?.label : '';
	$: speed = quickControls.service_tier;
	$: fastTier = ['fast', 'priority'].find((key) => Object.hasOwn(speed?.options ?? {}, key));
	$: standardTier = ['default', 'standard'].find((key) => Object.hasOwn(speed?.options ?? {}, key));
	$: hasFast = !!fastTier && (!!standardTier || !speed?.default);
	$: selectedTier = quickModel
		? (modelControls[quickModel.id]?.service_tier ?? speed?.default)
		: undefined;
	$: fastActive = hasFast && (selectedTier === 'fast' || selectedTier === 'priority');
	$: showQuickControls = !!modelPicker && (hasEffort || hasFast);
	$: if (!showQuickControls) quickControlsOpen = false;
	$: modelLabel = quickModel ? resolveLocalizedModelName(quickModel, $i18n.language) : '';
	$: quickSummary = [modelLabel, effortLabel, fastActive ? 'Fast' : ''].filter(Boolean).join(' · ');
	$: fastModeLabel = $i18n.language?.startsWith('zh') ? '快速模式' : 'Fast mode';
	$: standardModeLabel = $i18n.language?.startsWith('zh') ? '普通模式' : 'Standard mode';

	export const openModel = async () => {
		if (showQuickControls) {
			quickControlsOpen = true;
			await tick();
		}
		return openModelPicker();
	};

	const closeQuickControls = (event: MouseEvent) => {
		if (!quickControlsOpen || event.detail === 0 || !(event.target instanceof Element)) return;
		const target = event.target;
		if (quickTrigger?.contains(target) || quickPanel?.contains(target)) return;
		// The native selector and its submenus render outside the floating panel.
		if (target.closest('.rainy-effort-model-menu, .model-selector-child-menu, [aria-modal=true]')) {
			return;
		}
		quickControlsOpen = false;
	};

	$: rowClass = `focus-ring flex h-[1.6875rem] w-full cursor-pointer select-none items-center gap-2 rounded-xl px-2 text-start text-[0.8125rem] font-normal text-base-700 outline-hidden transition-colors duration-75 dark:text-base-100 ${$settings?.highContrastMode ? 'hover:bg-base-200! dark:hover:bg-base-800!' : 'hover:bg-base-50/40! dark:hover:bg-base-800/40!'}`;
	$: selectedClass = $settings?.highContrastMode
		? 'bg-base-200 dark:bg-base-800'
		: 'bg-base-50/70 dark:bg-base-800/60';
	const select = async (modelId: string, controlId: string, value: string) => {
		if (controlId === 'reasoning_effort') {
			const previous = params.model_controls;
			const overrides = getChatModelControls(undefined, previous);
			const next = value ? { ...overrides, [modelId]: { reasoning_effort: value } } : overrides;
			if (!value) delete next[modelId];
			params = { ...params, model_controls: next };
			saving = true;
			try {
				await onParamChange('model_controls', next);
			} catch (error) {
				if (params.model_controls === next) params = { ...params, model_controls: previous };
				toast.error(String(error));
			} finally {
				saving = false;
			}
			return;
		}

		const previous = accountModelControls;
		const modelOptions = { ...accountModelControls[modelId] };
		if (value) modelOptions[controlId] = value;
		else delete modelOptions[controlId];
		settings.set({
			...$settings,
			params: {
				...$settings.params,
				model_controls: { ...accountModelControls, [modelId]: modelOptions }
			}
		});
		saving = true;
		try {
			if (!(await updateUserSettings(getAccessToken(), { ui: { params: $settings.params } }))) {
				throw new Error($i18n.t('Failed to save settings'));
			}
		} catch (error) {
			settings.set({ ...$settings, params: { ...$settings.params, model_controls: previous } });
			toast.error(String(error));
		} finally {
			saving = false;
		}
	};
</script>

<svelte:window on:click|capture={closeQuickControls} />

{#snippet summary(model: Model, key: string, control: ModelControl)}
	<span class="min-w-0 flex-1 truncate text-start">{control.label}</span>
	<span class="max-w-[55%] truncate text-base-500 dark:text-base-400">
		{control.options[modelControls[model.id]?.[key] ?? control.default ?? '']?.label ??
			$i18n.t('Default')}
	</span>
	<ChevronRight className="size-3.5 shrink-0 text-base-400" />
{/snippet}

{#snippet choices(model: Model, key: string, control: ModelControl)}
	{#if control.description}
		<p class="px-2 py-1.5 text-xs leading-4 text-base-500 dark:text-base-400">
			{control.description}
		</p>
	{/if}
	<button
		type="button"
		role="menuitemradio"
		disabled={saving}
		aria-checked={!modelControls[model.id]?.[key]}
		class={`${rowClass} ${!modelControls[model.id]?.[key] ? selectedClass : ''}`}
		on:click={() => select(model.id, key, '')}
	>
		<span class="min-w-0 flex-1 truncate text-start">
			{$i18n.t('Default')}{#if control.options[control.default ?? '']?.label}{' · '}{control
					.options[control.default ?? ''].label}{/if}
		</span>
		{#if !modelControls[model.id]?.[key]}<Check className="size-3! shrink-0" />{/if}
	</button>
	{#each Object.entries(control.options) as [value, option] (value)}
		<button
			type="button"
			role="menuitemradio"
			disabled={saving}
			aria-checked={modelControls[model.id]?.[key] === value}
			class={`${rowClass} ${modelControls[model.id]?.[key] === value ? selectedClass : ''}`}
			on:click={() => select(model.id, key, value)}
		>
			<span class="min-w-0 flex-1 truncate text-start">{option.label}</span>
			{#if modelControls[model.id]?.[key] === value}<Check className="size-3! shrink-0" />{/if}
		</button>
	{/each}
{/snippet}

{#if showQuickControls && quickModel && modelPicker}
	<Dropdown
		side="top"
		align="end"
		visualViewportAware
		closeOnOutsideClick={false}
		contentClass="w-[20rem] max-w-[calc(100vw-1rem)] overscroll-contain"
		bind:show={quickControlsOpen}
	>
		<button
			type="button"
			bind:this={quickTrigger}
			data-rainy-effort-trigger
			aria-label={`${$i18n.t('Reasoning effort')} · ${quickSummary}`}
			title={quickSummary}
			class="focus-ring flex min-w-0 max-w-[12rem] items-center gap-1 rounded-lg px-2 py-1 text-[0.8125rem] text-base-700 transition-colors hover:bg-base-100 dark:text-base-200 dark:hover:bg-base-800"
		>
			<span class="min-w-0 truncate">{modelLabel}</span>
			{#if effortLabel}
				<span class="max-w-[50%] shrink-0 truncate text-base-500 dark:text-base-400">
					· {effortLabel}
				</span>
			{/if}
			{#if fastActive}
				<span class="fast-badge shrink-0 rounded-sm text-[0.625rem] font-semibold">Fast</span>
			{/if}
			<ChevronDown className="size-3.5 shrink-0 text-base-400" strokeWidth="1.5" />
		</button>
		<div slot="content" bind:this={quickPanel} class="w-full">
			<DropdownMenu className="w-full">
				<div class="p-2">
					<div class="flex items-center gap-2 px-2 pb-1">
						{#if hasFast && fastTier}
							<button
								type="button"
								class="fast-button focus-ring flex h-8 w-8 shrink-0 flex-col items-center justify-center rounded-lg text-base-500 leading-none transition-colors hover:bg-base-100 dark:text-base-400 dark:hover:bg-base-800 disabled:opacity-50"
								disabled={saving}
								aria-label={fastModeLabel}
								aria-pressed={fastActive}
								title={fastActive ? fastModeLabel : standardModeLabel}
								on:click={() =>
									select(
										quickModel.id,
										'service_tier',
										fastActive ? (standardTier ?? '') : fastTier
									)}
							>
								<span aria-hidden="true">⚡︎</span>
								{#if fastActive}
									<span aria-hidden="true" class="text-[0.625rem] font-semibold">Fast</span>
								{/if}
							</button>
						{/if}
						<div class="min-w-0 flex-1">{@render modelPicker(true)}</div>
					</div>
					{#if hasEffort}
						<div class="effort-slider">
							<ModelControlSlider
								control={effort}
								value={effortValue}
								disabled={saving}
								on:change={(event) => select(quickModel.id, 'reasoning_effort', event.detail)}
							/>
						</div>
					{/if}
				</div>
			</DropdownMenu>
		</div>
	</Dropdown>
{:else if modelPicker}
	{@render modelPicker(false)}
{/if}

{#if controlsAllowed || available.length > 0}
	<Dropdown
		align="end"
		visualViewportAware
		maxHeight="min(21rem, calc(100dvh - 2rem))"
		contentClass="overscroll-contain scrollbar-thin"
		onOpenChange={(open) => {
			active = null;
			controlsOpen = open && available.length === 0;
		}}
	>
		<Tooltip content={$i18n.t('Model controls')} placement="top">
			<button
				type="button"
				aria-label={$i18n.t('Model controls')}
				class="me-2 high-contrast:max-md:me-0 high-contrast:max-md:size-7.5 flex shrink-0 items-center justify-center text-base-500 transition-colors hover:text-base-700 dark:text-base-400 dark:hover:text-base-200"
			>
				<Knobs className="size-4" />
			</button>
		</Tooltip>
		<div slot="content">
			<DropdownMenu
				className="w-70 max-w-[calc(100vw-2rem)] max-h-[min(21rem,calc(100dvh-2rem))] overflow-y-auto overscroll-contain scrollbar-thin"
			>
				{#if $mobile && active}
					<button type="button" aria-label={$i18n.t('Back')} on:click={back}>
						<ChevronLeft className="size-3.5" />
						<span>{active.control.label}</span>
					</button>
					{@render choices(active.model, active.key, active.control)}
				{:else}
					{#each available as model (model.id)}
						{#if selectedModels.length > 1}
							<div class="truncate px-2 pt-1.5 pb-0.5 text-xs text-base-400 dark:text-base-500">
								{resolveLocalizedModelName(model, $i18n.language)}
							</div>
						{/if}
						{#each Object.entries(localizeModelControls(model, $i18n.language)) as [key, control] (key)}
							{#if control.display === 'slider'}
								<ModelControlSlider
									{control}
									value={modelControls[model.id]?.[key] ?? ''}
									disabled={saving}
									on:change={(event) => select(model.id, key, event.detail)}
								/>
							{:else if $mobile}
								<button
									type="button"
									aria-label={control.label}
									id={`model-control-${model.id}-${key}`}
									class={rowClass}
									on:click={(event) =>
										(active = { model, key, control, trigger: event.currentTarget })}
								>
									{@render summary(model, key, control)}
								</button>
							{:else}
								<DropdownSub
									maxWidth={240}
									contentClass="w-60 max-h-[calc(100dvh-2rem)] overflow-y-auto scrollbar-thin"
								>
									<button
										slot="trigger"
										type="button"
										aria-label={control.label}
										aria-haspopup="menu"
										class={rowClass}
									>
										{@render summary(model, key, control)}
									</button>
									{@render choices(model, key, control)}
								</DropdownSub>
							{/if}
						{/each}
					{/each}
					{#if controlsAllowed}
						{#if available.length}<hr class="border-base-200/30 dark:border-base-700/25" />{/if}
						<button
							type="button"
							class={`${rowClass} text-xs!`}
							aria-expanded={controlsOpen}
							on:click={() => (controlsOpen = !controlsOpen)}
						>
							<Tooltip
								as="span"
								content={$i18n.t(
									'Configure chat files, valves, system prompt, and advanced parameters.'
								)}
								allowHTML={false}
							>
								<span
									class="cursor-help underline decoration-dotted decoration-base-400/70 underline-offset-4 dark:decoration-base-500"
								>
									{$i18n.t('Controls')}
								</span>
							</Tooltip>
							<ChevronDown
								className={`ms-auto size-3.5 text-base-400 ${controlsOpen ? 'rotate-180' : ''}`}
								strokeWidth="1.5"
							/>
						</button>
						{#if controlsOpen}
							<div class="px-1.5 pb-1">
								<Controls embed={true} bind:chatFiles bind:params {onParamChange} />
							</div>
						{/if}
					{/if}
				{/if}
			</DropdownMenu>
		</div>
	</Dropdown>
{/if}

<style>
	.fast-badge,
	.fast-button[aria-pressed='true'] {
		background: #ffbf3c;
		color: #2c1a00;
	}
	.fast-badge {
		padding: 2px 4px;
		line-height: 1;
	}
	.effort-slider :global(.control-slider) {
		border-radius: 999px;
		--slider-fill: #436cf5;
	}
	.effort-slider :global(.pointer-events-none) {
		align-items: center;
		z-index: 1;
	}
	.effort-slider :global(.pointer-events-none > span) {
		width: 4px;
		height: 4px;
		background: var(--color-base-400);
		box-shadow: 0 0 0 1px var(--color-base-900);
	}
</style>
