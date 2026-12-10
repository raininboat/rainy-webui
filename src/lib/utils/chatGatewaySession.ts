// The gateway returns this JSON only to a recognized device whose Chat session has ended.
export function createChatGatewaySession(fetchOriginal: typeof fetch, onExpired: () => void) {
	let expired: Response | undefined;
	let checking: Promise<void> | undefined;
	let nextSocketCheck = 0;
	const configUrl = new URL('/api/config', location.origin).href;

	async function signalsExpiry(response: Response) {
		if (
			expired ||
			response.status !== 401 ||
			response.redirected ||
			!response.headers.get('content-type')?.includes('application/json')
		)
			return false;
		const body = await response
			.clone()
			.json()
			.catch(() => null);
		return body?.code === 'session_expired';
	}

	async function inspect(response: Response) {
		if ((await signalsExpiry(response)) && !expired) {
			expired = response.clone();
			onExpired();
		}
	}

	function check() {
		return (checking ??= fetchOriginal(configUrl, {
			cache: 'no-store',
			credentials: 'same-origin',
			signal: AbortSignal.timeout(5000)
		})
			.then(inspect)
			.catch(() => {})
			.finally(() => {
				checking = undefined;
			}));
	}

	return {
		async socketError() {
			if (expired || Date.now() < nextSocketCheck) return;
			nextSocketCheck = Date.now() + 60_000;
			await check();
		},
		async fetch(input: RequestInfo | URL, init?: RequestInit) {
			const url = new URL(input instanceof Request ? input.url : input.toString(), location.href);
			const protectedRequest =
				url.origin === location.origin &&
				(url.pathname.startsWith('/api/') || url.pathname === '/_app/version.json');
			if (protectedRequest && expired) return expired.clone();
			const response = await fetchOriginal(input, init);
			if (protectedRequest && response.status === 401) {
				if (
					url.href === configUrl &&
					(init?.method ?? (input instanceof Request ? input.method : 'GET')).toUpperCase() ===
						'GET'
				) {
					await inspect(response);
				} else if (await signalsExpiry(response)) {
					await check();
				}
			}
			return response;
		}
	};
}
