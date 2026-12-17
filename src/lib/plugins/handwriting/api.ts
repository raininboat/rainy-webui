import { WEBUI_API_BASE_URL } from '$lib/constants';
import { RAINY_ATTACHMENT_MACHINE, usesRainyAttachments } from '$lib/apis/rainyAttachments';

const url = `${WEBUI_API_BASE_URL}/machines/${RAINY_ATTACHMENT_MACHINE}/handwriting`;
const key = /^[a-f0-9]{64}$/;
export const canDraw = (temporary: boolean, models: string[], machine: string | null) =>
	models.length === 1 && !!models[0] && usesRainyAttachments(temporary, models, machine);

export type Drawing = {
	type: 'handwriting';
	name: string;
	itemId?: string;
	owner?: string;
	draft?: string;
	ink_id?: string;
	size?: number;
};

export const isDrawing = (file: unknown): file is Drawing =>
	(file as Drawing)?.type === 'handwriting';

export async function loadDrawing(inkId: string, signal: AbortSignal) {
	if (!key.test(inkId)) throw Error('手写图引用无效。');
	const response = await fetch(url + '/' + inkId, {
		headers: { Authorization: 'Bearer ' + localStorage.token },
		signal
	});
	if (!response.ok || response.headers.get('content-type') !== 'image/png')
		throw Error('手写图不可用。');
	return await response.blob();
}

export async function prepareDrawings(files: any[], owner: string) {
	const ready = [];
	let warn = false;
	// Upload one at a time. Do not replace the local draft if any part fails.
	for (const file of files) {
		if (!isDrawing(file)) {
			ready.push(file);
			continue;
		}
		let id = file.ink_id,
			size = file.size;
		if (file.draft) {
			if (file.owner !== owner) throw Error('当前账户无法使用这张手写草稿。');
			const response = await fetch(url, {
				method: 'POST',
				headers: {
					'Content-Type': 'application/octet-stream',
					Authorization: 'Bearer ' + localStorage.token
				},
				body: file.draft
			});
			const saved = await response.json().catch(() => ({}));
			if (!response.ok)
				throw Error(typeof saved.detail === 'string' ? saved.detail : '手写图上传失败，请重试。');
			id = saved.ink_id;
			size = saved.size;
			warn ||= saved.used >= saved.limit * 0.8;
		}
		if (!id || !key.test(id)) throw Error('手写图上传失败，请重试。');
		ready.push({ type: 'handwriting', ink_id: id, size, name: file.name, status: 'uploaded' });
	}
	return { ready, warn };
}

export async function saveToInbox(id: string) {
	if (!key.test(id)) throw Error('手写图引用无效。');
	const response = await fetch(url + '/' + id + '/save', {
		method: 'POST',
		headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + localStorage.token },
		body: '{}'
	});
	const result = await response.json().catch(() => ({}));
	if (!response.ok || !result.name) throw Error('暂时无法存入收件箱，请重试。');
	return result.name;
}
