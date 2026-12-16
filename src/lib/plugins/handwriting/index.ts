import { getContext, setContext } from 'svelte';
import { get, writable, type Writable } from 'svelte/store';
import { toast } from 'svelte-sonner';
import { isDrawing, prepareDrawings, type Drawing } from './api';

type Composer = { open: (source?: Drawing | string) => void; owner: string };
const key = Symbol('handwriting');
export const useHandwriting = () => getContext<Writable<Composer | null>>(key) ?? writable(null);

// Never send a drawing to a different composer when switching panes or models.
export function installHandwriting() {
	const composer = setContext(key, writable<Composer | null>(null));
	let pending = false;
	let storageWarning = false;
	return {
		restore: (files: any[], owner?: string) =>
			files.filter((file) => !isDrawing(file) || !file.draft || file.owner === owner),
		hasDrawings: (files: unknown[]) => files.some(isDrawing),
		saveLocal(key: string, draft: { files?: unknown[] }) {
			if (!draft.files?.some(isDrawing)) return false;
			// The pen engine already batches strokes. Avoid a second debounce on page hide.
			try {
				sessionStorage.setItem(key, JSON.stringify(draft));
				storageWarning = false;
			} catch {
				if (!storageWarning) toast.warning('本地草稿空间不足，离开页面前请先发送。');
				storageWarning = true;
			}
			return true;
		},
		async prepare(files: unknown[]) {
			const target = get(composer);
			if (pending) return null;
			if (!target) {
				toast.error('请切回 Rainy 工作区的普通 Codex 会话后发送手写图。');
				return null;
			}
			pending = true;
			try {
				const { ready, warn } = await prepareDrawings(files, target.owner);
				if (target !== get(composer)) return null;
				if (warn) toast.warning('手写空间已使用 80% 以上。建议导出需要的图片并清理旧消息。');
				return ready;
			} catch (error) {
				toast.error(error instanceof Error ? error.message : '手写图上传失败，草稿已保留。');
				return null;
			} finally {
				pending = false;
			}
		}
	};
}
