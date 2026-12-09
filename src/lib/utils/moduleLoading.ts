import { toast } from 'svelte-sonner';

const notified = new Set<string>();

export function notifyModuleFailure(feature: string, message: string) {
	if (notified.has(feature)) return;
	notified.add(feature);
	toast.error(message);
}

export function usesRainyModuleLoading() {
	return 'rainyImport' in window;
}
