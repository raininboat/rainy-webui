export function visualizationGrantUrl(value: unknown, previewOrigin: string, chatOrigin: string) {
	if (typeof value !== 'string') throw new Error('The visualization grant has no URL');

	const url = new URL(value);
	const secure =
		url.protocol === 'https:' ||
		(url.protocol === 'http:' && ['127.0.0.1', '[::1]', 'localhost'].includes(url.hostname));
	if (
		!secure ||
		url.origin !== previewOrigin ||
		url.origin === chatOrigin ||
		url.username ||
		url.password ||
		url.search ||
		url.hash ||
		!/^\/v\/[A-Za-z0-9_-]{43}$/.test(url.pathname)
	)
		throw new Error('The visualization grant has an invalid URL');
	return url.href;
}
