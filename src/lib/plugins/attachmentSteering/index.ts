import { RAINY_ATTACHMENT_MACHINE, usesRainyAttachments } from '$lib/apis/rainyAttachments';

type QueueFile = {
	type: string;
	status?: string;
	id?: string;
	attachment_id?: string;
	machine_id?: string;
	session_id?: string | null;
	path?: string;
};

// Only staged uploads can be resolved by the server without the original browser session.
export function canQueueFiles(
	files: QueueFile[],
	activeModel: string | undefined,
	selected: string[]
) {
	if (!files.some((file) => file.type === 'filesystem')) return true;
	if (
		!activeModel ||
		selected.length !== 1 ||
		selected[0] !== activeModel ||
		!usesRainyAttachments(false, selected, null)
	)
		return false;

	return files.every(
		(file) =>
			file.type === 'handwriting' ||
			(file.type === 'filesystem' &&
				file.status === 'uploaded' &&
				file.machine_id === RAINY_ATTACHMENT_MACHINE &&
				!file.session_id &&
				!!file.path &&
				!!file.attachment_id &&
				file.attachment_id === file.id)
	);
}
