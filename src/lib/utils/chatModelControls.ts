type ModelControls = Record<string, Record<string, string>>;

export function getChatModelControls(
	accountControls?: ModelControls | null,
	chatControls?: ModelControls | null
): ModelControls {
	const selections = new Map<string, Record<string, string>>();
	for (const [modelId, options] of Object.entries(accountControls ?? {})) {
		const accountOptions = { ...options };
		delete accountOptions.reasoning_effort;
		if (Object.keys(accountOptions).length) selections.set(modelId, accountOptions);
	}
	for (const [modelId, options] of Object.entries(chatControls ?? {})) {
		const effort = options?.reasoning_effort;
		if (typeof effort === 'string' && effort) {
			selections.set(modelId, { ...selections.get(modelId), reasoning_effort: effort });
		}
	}
	return Object.fromEntries(selections);
}
