// R2. The answer is a sparse 16 x 10 array of 100 x 100 pixel tiles.
// Each pixel is transparent or one of three pens at five opacity levels.
// No arbitrary image decoders, URLs, markup or device-size-dependent geometry.
const edge = 100,
	columns = 16,
	total = 160,
	area = edge * edge;
const colors = [
	[23, 49, 60],
	[189, 63, 50],
	[21, 102, 193]
];
const maxLength = 1070000;
const fail = (): never => {
	throw Error('无效的画布图块');
};
function unpack(value: string) {
	if (typeof value !== 'string' || !value.length || value.length > 6668 || value.length % 4) fail();
	const bytes = atob(value);
	if (!bytes.length || bytes.length > 5001 || btoa(bytes) !== value) fail();
	const pixels = new Uint8Array(area);
	let any = 0,
		i = 1,
		pos = 0;
	const kind = bytes.charCodeAt(0);
	if (kind === 0 && bytes.length === 5001) {
		while (i < bytes.length) {
			const pair = bytes.charCodeAt(i++);
			pixels[pos++] = pair >> 4;
			pixels[pos++] = pair & 15;
			any |= pair;
		}
	} else if (kind === 1) {
		while (i < bytes.length) {
			const byte = bytes.charCodeAt(i++),
				color = byte >> 4;
			let n = (byte & 15) + 1;
			if (n === 16) {
				if (i === bytes.length) fail();
				n += bytes.charCodeAt(i++);
			}
			if (pos + n > area) fail();
			if (color) pixels.fill(color, pos, pos + n);
			any |= color;
			pos += n;
		}
	}
	if (pos !== area || !any) fail();
	return pixels;
}
function entries(value: string): [number, string][] {
	if (typeof value !== 'string' || !value.startsWith('R2|') || value.length > maxLength) fail();
	const fields = value.slice(3).split('|', total + 1);
	if (fields.length > total) fail();
	let last = -1;
	return fields.map((field) => {
		const split = field.indexOf(':'),
			name = field.slice(0, split),
			index = Number(name);
		if (
			split < 1 ||
			split > 3 ||
			!Number.isInteger(index) ||
			String(index) !== name ||
			index <= last ||
			index >= total
		)
			fail();
		last = index;
		return [index, field.slice(split + 1)];
	});
}
export function draw(ctx: CanvasRenderingContext2D, value: string) {
	for (const [index, tile] of entries(value)) {
		const pixels = unpack(tile),
			image = ctx.createImageData(edge, edge),
			rgba = image.data;
		for (let i = 0; i < area; i++) {
			const c = pixels[i] - 1;
			if (c < 0) continue;
			const rgb = colors[Math.floor(c / 5)],
				j = i * 4;
			rgba[j] = rgb[0];
			rgba[j + 1] = rgb[1];
			rgba[j + 2] = rgb[2];
			rgba[j + 3] = 51 * (1 + (c % 5));
		}
		ctx.putImageData(image, (index % columns) * edge, Math.floor(index / columns) * edge);
	}
}
// Run of 1..15 uses one byte. 16..271 uses a second byte. Dense tiles
// switch to packed nibbles so even arbitrary scribbling has a fixed bound.
function pack(pixels: Uint8Array) {
	const bytes = new Uint8Array(5001);
	bytes[0] = 1;
	let n = 1;
	for (let i = 0; i < area; ) {
		const start = i,
			c = pixels[i++];
		while (i - start < 271 && i < area && pixels[i] === c) i++;
		const len = i - start;
		if (n + (len >= 16 ? 2 : 1) > 5000) {
			bytes[0] = 0;
			for (let j = 0; j < area; j += 2) bytes[1 + (j >> 1)] = (pixels[j] << 4) | pixels[j + 1];
			n = bytes.length;
			break;
		}
		bytes[n++] = (c << 4) | Math.min(15, len - 1);
		if (len >= 16) bytes[n++] = len - 16;
	}
	return btoa(String.fromCharCode(...bytes.subarray(0, n)));
}
export function encode(
	ctx: CanvasRenderingContext2D,
	previous = '',
	dirty: Set<number> | null = null
) {
	const tiles = new Map(dirty && previous ? entries(previous) : []);
	const ids = dirty ? [...dirty] : Array.from({ length: total }, (_, i) => i);
	const full = ids.length > 24 ? ctx.getImageData(0, 0, 1600, 1000).data : null;
	const pixels = new Uint8Array(area);
	for (const index of ids) {
		if (!Number.isInteger(index) || index < 0 || index >= total) fail();
		const x = (index % columns) * edge,
			y = Math.floor(index / columns) * edge;
		const data = full || ctx.getImageData(x, y, edge, edge).data;
		let any = 0;
		for (let row = 0, k = 0; row < edge; row++) {
			let j = full ? 4 * ((y + row) * 1600 + x) : 4 * row * edge;
			for (let col = 0; col < edge; col++, j += 4, k++) {
				const level = Math.round(data[j + 3] / 51);
				if (!level) {
					pixels[k] = 0;
					continue;
				}
				const color = data[j] > 100 ? 5 : data[j + 2] > 125 ? 10 : 0;
				pixels[k] = color + level;
				any = 1;
			}
		}
		if (any) tiles.set(index, pack(pixels));
		else tiles.delete(index);
	}
	if (!tiles.size) return '';
	return (
		'R2|' +
		[...tiles]
			.sort(([a], [b]) => a - b)
			.map(([i, v]) => i + ':' + v)
			.join('|')
	);
}

// Lossless WebP and legacy PNG share the same white-paper palette. Recover the 15 pen levels on a copy,
// keeping the original message immutable and the paper transparent to the eraser.
export async function copyDrawing(blob: Blob) {
	const img = new Image();
	img.src = URL.createObjectURL(blob);
	try {
		await img.decode();
		if (img.naturalWidth !== 1600 || img.naturalHeight !== 1000) throw Error('手写图尺寸无效。');
		const canvas = document.createElement('canvas');
		canvas.width = 1600;
		canvas.height = 1000;
		const ctx = canvas.getContext('2d', { willReadFrequently: true })!;
		ctx.drawImage(img, 0, 0);
		const palette = new Map<number, number[]>();
		for (const rgb of colors)
			for (let level = 1; level <= 5; level++) {
				const key = rgb.reduce(
					(n, c) => 256 * n + Math.round(((5 - level) * 255 + level * c) / 5),
					0
				);
				palette.set(key, [...rgb, level * 51]);
			}
		const image = ctx.getImageData(0, 0, 1600, 1000),
			data = image.data;
		for (let i = 0; i < data.length; i += 4) {
			const key = data[i] * 65536 + data[i + 1] * 256 + data[i + 2];
			if (key === 0xffffff) data[i + 3] = 0;
			else {
				const rgba = palette.get(key);
				if (!rgba) throw Error('手写图颜色无法还原。');
				data.set(rgba, i);
			}
		}
		ctx.putImageData(image, 0, 0);
		return encode(ctx);
	} finally {
		URL.revokeObjectURL(img.src);
	}
}
