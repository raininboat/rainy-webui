import { WEBUI_API_BASE_URL } from '$lib/constants';

export const RAINY_ATTACHMENT_MACHINE = 'rainy-workspace';

type AttachmentReference = {
	machine_id: string;
	attachment_id: string;
	project_directory?: string | null;
};

type StagedAttachment = {
	id: string;
	path: string;
	name: string;
	size: number;
	content_type: string;
	expires_at: number;
	project_root?: string;
};

const collectionUrl = (machine: string) =>
	`${WEBUI_API_BASE_URL}/machines/${encodeURIComponent(machine)}/chat-attachments`;

export const rainyAttachmentUrl = (item: AttachmentReference, action: 'content' | 'save') =>
	`${collectionUrl(item.machine_id)}/${encodeURIComponent(item.attachment_id)}/${action}`;

export const usesRainyAttachments = (
	temporary: boolean,
	modelIds: string[],
	machine: string | null
) => {
	if (temporary) return false;
	const selected = modelIds.filter(Boolean);
	if (selected.length === 0) return !machine || machine === RAINY_ATTACHMENT_MACHINE;
	return (
		selected.length === 1 && selected[0].startsWith(`agent:${RAINY_ATTACHMENT_MACHINE}:codex:`)
	);
};

export const stageRainyAttachment = async (token: string, file: File) => {
	const form = new FormData();
	form.append('file', file);
	const response = await fetch(collectionUrl(RAINY_ATTACHMENT_MACHINE), {
		method: 'POST',
		headers: { Authorization: `Bearer ${token}` },
		body: form
	});
	const data = await response.json().catch(() => ({}));
	if (!response.ok) {
		throw new Error(typeof data.detail === 'string' ? data.detail : '暂存附件上传失败。');
	}
	if (
		typeof data.id !== 'string' ||
		typeof data.path !== 'string' ||
		typeof data.name !== 'string' ||
		!Number.isFinite(data.expires_at)
	) {
		throw new Error('附件服务器返回了无效的引用。');
	}
	return data as StagedAttachment;
};

export const saveRainyAttachment = async (token: string, item: AttachmentReference) => {
	const response = await fetch(rainyAttachmentUrl(item, 'save'), {
		method: 'POST',
		headers: {
			Authorization: `Bearer ${token}`,
			'Content-Type': 'application/json'
		},
		body: JSON.stringify(item.project_directory ? { directory: item.project_directory } : {})
	});
	const data = await response.json().catch(() => ({}));
	if (!response.ok || typeof data.path !== 'string') {
		throw new Error(typeof data.detail === 'string' ? data.detail : '保存附件失败。');
	}
	return data.path as string;
};
