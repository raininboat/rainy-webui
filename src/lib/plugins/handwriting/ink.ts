// Adapted from the polymer course pen engine. All gesture state belongs to one composer.
import { draw, encode } from './raster';
type Point = [number, number];
type View = { k: number; x: number; y: number };
type Layer = CanvasRenderingContext2D;
type Stroke = { pen: number; points: Point[]; eraser: number; clear?: boolean };
type Active = Stroke & { rawTime?: number; id: number; rect: DOMRect; type: string };
type Gesture = { anchor: Point; rect: DOMRect; mouse?: number; k?: number; span?: number };
export type InkState = {
	penOnly: boolean;
	erase: boolean;
	bold: boolean;
	color: number;
	zoom: number;
	undo: boolean;
	redo: boolean;
	ink: boolean;
};
export const initial: InkState = {
	penOnly: true,
	erase: false,
	bold: false,
	color: 0,
	zoom: 1,
	undo: false,
	redo: false,
	ink: false
};
const travel = (a: Point, b: Point) => Math.abs(a[0] - b[0]) + Math.abs(a[1] - b[1]);
const width = 1600,
	height = 1000;
export const colors = ['#17313c', '#bd3f32', '#1566c1'];
const historyLimit = 100;
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const maxZoom = 4;
// In logical canvas coordinates, screen = paper * scale + offset. Use the
// inverse for both pen and eraser. The viewport never enters the ink record.
const under = (v: View, p: Point): Point => [(p[0] - v.x) / v.k, (p[1] - v.y) / v.k];
function viewport(scale: number, anchor: Point, target: Point) {
	const k = clamp(scale, 1, maxZoom);
	return {
		k,
		x: clamp(target[0] - anchor[0] * k, (1 - k) * width, 0),
		y: clamp(target[1] - anchor[1] * k, (1 - k) * height, 0)
	};
}
function screenPoint(e: { clientX: number; clientY: number }, r: DOMRect): Point {
	return [((e.clientX - r.left) * width) / r.width, ((e.clientY - r.top) * height) / r.height];
}
function pinch(touches: Map<number, PointerEvent>, rect: DOMRect) {
	const [a, b] = touches.values();
	const midpoint = screenPoint(
		{ clientX: (a.clientX + b.clientX) / 2, clientY: (a.clientY + b.clientY) / 2 },
		rect
	);
	return { midpoint, span: Math.max(8, Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY)) };
}

export function mount(
	canvas: HTMLCanvasElement,
	value: string,
	onChange: (result: string) => void,
	onState: (state: InkState) => void
) {
	let color = 0,
		bold = false,
		penOnly = navigator.maxTouchPoints > 0;
	const lifetime = new AbortController();
	const captureOptions = { capture: true, passive: false, signal: lifetime.signal };
	const ctx = canvas.getContext('2d', { desynchronized: true })!;
	if (!ctx) throw Error('此浏览器无法使用画布。');
	function refresh() {
		onState({
			color,
			bold,
			penOnly,
			erase,
			zoom: view.k,
			undo: !!past.length,
			redo: !!future.length,
			ink: hasInk
		});
	}
	ctx.lineCap = 'round';
	ctx.lineJoin = 'round';
	function buffer() {
		const c = document.createElement('canvas');
		c.width = width;
		c.height = height;
		const layer = c.getContext('2d', { willReadFrequently: true })!;
		layer.lineJoin = layer.lineCap = 'round';
		return layer;
	}
	// Transparent erasure reveals the paper grid and works identically on
	// previously flattened strokes. Its width is fixed at the start of a drag.
	function paint(ctx: Layer, { pen, points, eraser }: Stroke, start = 0, scale = 1) {
		ctx.globalCompositeOperation = eraser ? 'destination-out' : 'source-over';
		ctx.strokeStyle = ctx.fillStyle = colors[pen % 3];
		ctx.lineWidth = eraser || (pen < 3 ? 4 : 8);
		ctx.beginPath();
		const [x, y] = points[start];
		if (points.length === start + 1) {
			ctx.arc(x, y, ctx.lineWidth / 2, 0, Math.PI * 2);
			ctx.fill();
		} else {
			ctx.moveTo(x, y);
			for (let i = start + 1; i < points.length; i++) {
				const p = points[i];
				// A shallow bend gently continues the previous direction, but the curve
				// ends at this sample now. Limit the bow to 0.8 raster pixels at any zoom.
				// First segments, taps, sharp corners and reversals stay exact.
				if (i >= 2) {
					const a = points[i - 2],
						b = points[i - 1];
					const ux = b[0] - a[0],
						uy = b[1] - a[1],
						dx = p[0] - b[0],
						dy = p[1] - b[1];
					const dot = ux * dx + uy * dy,
						cross = ux * dy - uy * dx;
					if (cross && dot > Math.abs(cross) && ux * ux + uy * uy >= 9 && dx * dx + dy * dy >= 9) {
						const len2 = dx * dx + dy * dy;
						let bend = (0.32 * cross) / dot;
						if (bend * bend * len2 * scale * scale > 2.56)
							bend = (Math.sign(bend) * 1.6) / (scale * Math.sqrt(len2));
						ctx.quadraticCurveTo(
							b[0] + dx * 0.5 + dy * bend,
							b[1] + dy * 0.5 - dx * bend,
							p[0],
							p[1]
						);
						continue;
					}
				}
				ctx.lineTo(p[0], p[1]);
			}
			ctx.stroke();
		}
	}

	const center: Point = [width / 2, height / 2],
		touches = new Map<number, PointerEvent>();
	let view = viewport(1, center, center),
		gesture: Gesture | null = null,
		frame = 0;
	let active: Active | null = null,
		erase = false,
		lastPen = -Infinity;
	const past: Stroke[] = [],
		future: Stroke[] = [];
	let base: Layer | null = null,
		sheet: Layer | null = null,
		trimmed = false,
		hasInk = !!value;
	if (value) {
		base = buffer();
		draw(base, value);
	}
	// Flatten one retired action into the background, never a copy of a full
	// sheet per action. A clear stays reversible until it leaves the window.
	function fold(stroke: Stroke) {
		if (!base) base = buffer();
		if (stroke.clear) base.clearRect(0, 0, width, height);
		else paint(base, stroke);
	}
	function render(layer: Layer, { k = 1, x = 0, y = 0 } = {}) {
		layer.setTransform(1, 0, 0, 1, 0, 0);
		layer.clearRect(0, 0, width, height);
		layer.setTransform(k, 0, 0, k, x, y);
		const start = past.findLastIndex((action) => action.clear) + 1;
		if (!start && base) {
			layer.globalCompositeOperation = 'source-over';
			layer.drawImage(base.canvas, 0, 0);
		}
		for (let i = start; i < past.length; i++) paint(layer, past[i], 0, k);
	}
	function repaint() {
		if (frame) {
			window.cancelAnimationFrame(frame);
			frame = 0;
		}
		render(ctx, view);
	}
	function redrawView() {
		frame = 0;
		const { k, x, y } = view;
		// Align the 40-unit dot grid to the paper even when the CSS size changes.
		const gx = (40 * k) / width,
			gy = (40 * k) / height;
		canvas.style.backgroundSize = 100 * gx + '% ' + 100 * gy + '%';
		canvas.style.backgroundPosition =
			(100 * x) / (width * (1 - gx)) + '% ' + (100 * y) / (height * (1 - gy)) + '%';
		refresh();
		repaint();
	}
	function moveView(scale: number, anchor: Point, target: Point) {
		view = viewport(scale, anchor, target);
		if (!frame) frame = window.requestAnimationFrame(redrawView);
	}
	function zoomButton(action: string) {
		if (active || gesture) return;
		const levels = [1, 1.5, 2, 3, 4];
		const k =
			action === 'fit'
				? 1
				: action === 'plus'
					? levels.find((n) => n > view.k + 0.005) || 4
					: levels.reverse().find((n) => n < view.k - 0.005) || 1;
		view = viewport(k, under(view, center), center);
		if (frame) window.cancelAnimationFrame(frame);
		redrawView();
	}
	let timer = 0,
		dirtySince = 0;
	let previous = value,
		changed: Stroke[] | null = [],
		rebuild = true;
	// Index only the touched 100 × 100 tiles. Include brush radius, AA fringe
	// and the small deflection of a smoothed segment on either side of a seam.
	function dirtyTiles() {
		if (!changed || changed.some((s) => s.clear)) return null;
		const dirty = new Set<number>();
		for (const { points, pen, eraser } of changed) {
			const margin = (eraser || (pen < 3 ? 4 : 8)) / 2 + 2;
			let last = points[0];
			for (const p of points) {
				const x0 = Math.max(0, Math.floor((Math.min(last[0], p[0]) - margin) / 100));
				const x1 = Math.min(15, Math.floor((Math.max(last[0], p[0]) + margin) / 100));
				const y0 = Math.max(0, Math.floor((Math.min(last[1], p[1]) - margin) / 100));
				const y1 = Math.min(9, Math.floor((Math.max(last[1], p[1]) + margin) / 100));
				for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) dirty.add(y * 16 + x);
				last = p;
			}
		}
		return dirty;
	}
	function snapshot() {
		// If undo returns all the way to the imported answer, restore the exact
		// original until it is edited again. Invalidate any newer canvas contents.
		if (!past.length && !trimmed) {
			rebuild = true;
			return value;
		}
		if (past.at(-1)?.clear) {
			rebuild = true;
			return '';
		}
		// Never read back the zoomed screen bitmap. On ordinary idle saves, draw
		// only new strokes onto the previous unzoomed sheet and encode dirty tiles.
		if (!sheet) sheet = buffer();
		if (rebuild || !changed) render(sheet);
		else for (const stroke of changed) paint(sheet, stroke);
		rebuild = false;
		return encode(sheet, previous || '', dirtyTiles());
	}
	function publish() {
		clearTimeout(timer);
		timer = 0;
		const result = snapshot();
		previous = result;
		changed = [];
		hasInk = !!result;
		refresh();
		onChange(result);
	}
	function afterPause() {
		if (active) {
			timer = window.setTimeout(afterPause, 120);
			return;
		}
		publish();
	}
	function queueChange() {
		if (!timer) dirtySince = performance.now();
		else clearTimeout(timer);

		// Continuous writing gets periodic checkpoints between strokes.
		timer = window.setTimeout(afterPause, performance.now() - dirtySince >= 1500 ? 0 : 180);
	}
	function commit(stroke: Stroke, action = 'draw') {
		if (action === 'undo') future.push(stroke);
		else {
			if (action !== 'redo') future.length = 0;
			past.push(stroke);
			if (past.length > historyLimit) {
				fold(past.shift()!);
				trimmed = true;
			}
		}
		if (changed) {
			if (changed.length < historyLimit) changed.push(stroke);
			else changed = null;
		}
		if (action === 'draw') {
			// Already on screen. Neither raster encoding nor a page repaint belongs
			// on the hot path between this pen-up and the next pen-down.
			hasInk = true;
			refresh();
			queueChange();
		} else {
			rebuild = true;
			repaint();
			publish();
			refresh();
		}
	}
	function command(action: string) {
		if (['minus', 'fit', 'plus'].includes(action)) return zoomButton(action);
		if (active || gesture) return;
		if (action === 'undo' && past.length) return commit(past.pop()!, action);
		if (action === 'redo' && future.length) return commit(future.pop()!, action);
		if (action === 'clear' && hasInk)
			return commit({ clear: true, points: [], pen: 0, eraser: 0 }, action);
		if (action === 'erase') erase = !erase;
		if (action === 'pen') penOnly = !penOnly;
		if (action === 'bold') {
			bold = !bold;
			erase = false;
		}
		if (['0', '1', '2'].includes(action)) {
			color = Number(action);
			erase = false;
		}
		refresh();
	}
	function add(event: PointerEvent) {
		const { rect, points } = active!;
		const [sx, sy] = screenPoint(event, rect);
		// A pen sliding over a toolbar must not draw a line along the paper edge.
		if (active!.type === 'pen' && points.length && (sx < 0 || sx > width || sy < 0 || sy > height))
			return;
		const [x, y] = under(view, [clamp(sx, 0, width), clamp(sy, 0, height)]);
		const p: Point = [clamp(Math.round(x), 0, width - 1), clamp(Math.round(y), 0, height - 1)];
		const last = points.at(-1);
		if (last && !travel(last, p)) return;
		points.push(p);
	}
	// Deliver every physical point immediately. No length or path limit is
	// imposed on a live stroke, even if it outgrows the legacy wire format.
	function sample(e: PointerEvent) {
		const a = active!,
			count = a.points.length;
		if (e.type === 'pointermove' || e.type === 'pointerrawupdate') {
			// A move can contain both previously painted raw samples and a new tip.
			const cutoff = e.type === 'pointermove' ? a.rawTime : undefined;
			if (cutoff !== undefined && e.timeStamp < cutoff) return;
			for (const p of e.getCoalescedEvents?.() || []) {
				if (cutoff === undefined || p.timeStamp > cutoff) add(p);
			}
			if (e.type === 'pointerrawupdate') a.rawTime = e.timeStamp;
		}
		add(e);
		if (a.points.length > count) paint(ctx, a, Math.max(0, count - 1), view.k);
	}
	function finish(e?: PointerEvent) {
		if (!active || (e && e.pointerId !== active.id)) return;
		if (e?.type === 'pointerup') sample(e);
		const { eraser, points, pen, type } = active;
		active = null;
		if (type === 'pen') lastPen = performance.now();
		if (!eraser || hasInk) commit({ eraser, pen, points });
	}
	function capture(e: PointerEvent) {
		e.preventDefault();
		try {
			canvas.setPointerCapture(e.pointerId);
		} catch {}
	}
	// A second finger converts a provisional finger stroke (or erasure) into
	// navigation. No stroke is committed, even when one finger lifts first.
	function startTouch(e: PointerEvent) {
		if ((active && active.type !== 'touch') || gesture || touches.size >= 2) return false;
		capture(e);
		touches.set(e.pointerId, e);
		if (touches.size === 1) return !penOnly && performance.now() - lastPen >= 500;
		if (active) {
			active = null;
			repaint();
		}
		const rect = canvas.getBoundingClientRect();
		const { midpoint, span } = pinch(touches, rect);
		gesture = { rect, span, k: view.k, anchor: under(view, midpoint) };

		return false;
	}
	function endPointer(e: PointerEvent) {
		const finger = touches.delete(e.pointerId);
		if (gesture && (gesture.mouse === e.pointerId || (finger && gesture.mouse === undefined))) {
			gesture = null;
			if (frame) {
				window.cancelAnimationFrame(frame);
				redrawView();
			}
		}
		finish(e);
	}
	// Capture can fail. Only follow a pen stroke that started on this canvas.
	const releaseOutside = (e: PointerEvent) => {
		if (e.target !== canvas && active?.type === 'pen' && e.pointerType === 'pen') finish(e);
	};
	window.addEventListener('pointerup', releaseOutside, captureOptions);
	window.addEventListener('pointercancel', releaseOutside, captureOptions);
	window.addEventListener(
		'blur',
		() => {
			if (active?.type === 'pen') finish();
		},
		{ signal: lifetime.signal }
	);
	// Some tablets dispatch a separate stylus touch for native gestures.
	canvas.addEventListener(
		'touchstart',
		(e) => {
			if (
				e.cancelable &&
				Array.from(e.changedTouches).some((t) => 'touchType' in t && t.touchType === 'stylus')
			)
				e.preventDefault();
		},
		captureOptions
	);
	for (const name of ['contextmenu', 'selectstart', 'dragstart']) {
		canvas.addEventListener(name, (e) => e.preventDefault(), captureOptions);
	}
	canvas.addEventListener(
		'pointerdown',
		(e) => {
			const type = e.pointerType,
				isPen = type === 'pen';
			if (e.button !== 0 && !(isPen && e.button === 5)) return;
			if (type === 'touch') {
				if (!startTouch(e)) return;
			} else if (isPen) {
				// A new contact is a hard boundary even if the previous up never arrived.
				if (active?.type === 'pen') finish();
				if (active && active.type !== 'touch') return;
				// A pen takes priority over palm contacts, even during navigation.
				touches.clear();
				gesture = null;
				if (active) {
					active = null;
					repaint();
				}
			} else if (penOnly) {
				if (type === 'mouse' && view.k > 1 && !gesture && !active && !touches.size) {
					capture(e);
					const rect = canvas.getBoundingClientRect();
					gesture = { mouse: e.pointerId, rect, anchor: under(view, screenPoint(e, rect)) };
				}
				return;
			}
			if (active || gesture) return;
			if (frame) {
				window.cancelAnimationFrame(frame);
				redrawView();
			}
			if (type !== 'touch') capture(e);
			if (document.activeElement !== canvas) canvas.focus({ preventScroll: true });
			const rect = canvas.getBoundingClientRect();
			active = {
				id: e.pointerId,
				type,
				rect,
				points: [],
				pen: color + (bold ? 3 : 0),
				eraser: erase || e.button === 5 ? (20 * width) / (rect.width * view.k) : 0
			};
			sample(e);
		},
		captureOptions
	);
	function penEvent(e: PointerEvent) {
		if (active?.type !== 'pen' || e.pointerId !== active.id) return;
		if (e.cancelable) e.preventDefault();
		sample(e);
	}
	canvas.addEventListener('pointerrawupdate', penEvent as EventListener, captureOptions);
	canvas.addEventListener(
		'pointermove',
		(e) => {
			if (active?.type === 'pen') return penEvent(e);
			if (touches.has(e.pointerId)) {
				touches.set(e.pointerId, e);
				if (gesture && touches.size === 2) {
					const { midpoint, span } = pinch(touches, gesture.rect);
					moveView((gesture.k! * span) / gesture.span!, gesture.anchor, midpoint);
					return;
				}
			}
			if (gesture?.mouse === e.pointerId) {
				moveView(view.k, gesture.anchor, screenPoint(e, gesture.rect));
				return;
			}
			if (!active || e.pointerId !== active.id) return;
			sample(e);
		},
		captureOptions
	);
	for (const name of ['pointerup', 'pointercancel', 'lostpointercapture'])
		canvas.addEventListener(name, endPointer as EventListener, captureOptions);

	redrawView();
	function flush() {
		if (timer) publish();
		return previous;
	}
	return {
		command,
		flush,
		busy: () => !!(active || gesture),
		destroy() {
			lifetime.abort();
			if (frame) window.cancelAnimationFrame(frame);
			clearTimeout(timer);
		}
	};
}
