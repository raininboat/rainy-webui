import type { Plugin } from 'vite';

// Keep route recovery next to the deployment preloader. A plain upstream build
// has no Rainy loader and continues to run the standard SvelteKit paths.
export function kitModuleRecovery(): Plugin {
	return {
		name: 'rainy-kit-module-recovery',
		apply: 'build',
		enforce: 'pre',
		transform(source, id, options) {
			if (options?.ssr || !id.endsWith('/@sveltejs/kit/src/runtime/client/client.js')) return;
			const replacements = [
				[
					').map((load) => load[1]())',
					').map((load) => window.rainyWarmCode ? window.rainyWarmCode(load[1]) : load[1]())'
				],
				[
					'void default_layout_loader();\n\tvoid default_error_loader();',
					`for (const loader of [default_layout_loader, default_error_loader]) {
		void (window.rainyWarmCode ? window.rainyWarmCode(loader) : loader());
	}`
				],
				[
					'let status = get_status(err);',
					'if (window.rainyIsAssetError?.(err)) throw err;\n\t\t\t\tlet status = get_status(err);'
				],
				[
					'let navigation_result = intent && (await load_route(intent));',
					`let navigation_result;
	try {
		navigation_result = intent && (await load_route(intent));
	} catch (error) {
		if (!started || !window.rainyIsAssetError?.(error)) throw error;
		nav.reject(error);
		if (token === nav_token) {
			block();
			is_navigating = false;
			stores.navigating.set(navigating.current = null);
			window.rainyShowRouteFailure(error);
		}
		return;
	}`
				],
				[
					'// reset invalidation only after a finished navigation',
					'window.rainyClearRouteFailure?.();\n\n\t// reset invalidation only after a finished navigation'
				]
			];
			for (const [before, after] of replacements) {
				if (source.split(before).length !== 2) {
					this.error(`Unexpected SvelteKit module loader: ${before}`);
				}
				source = source.replace(before, after);
			}
			return source;
		}
	};
}
