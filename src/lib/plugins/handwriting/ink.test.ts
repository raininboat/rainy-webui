import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount } from './ink';

function board() {
	const outside = Object.assign(new EventTarget(), { setTimeout });
	const canvas = Object.assign(new EventTarget(), {
		style: {},
		focus() {},
		getContext: () => ctx,
		getBoundingClientRect: () => ({ left: 0, top: 0, width: 1600, height: 1000 }),
		setPointerCapture: () => {
			throw new Error('Capture unavailable');
		}
	});
	vi.stubGlobal('window', outside);
	vi.stubGlobal('document', { activeElement: canvas });
	vi.stubGlobal('navigator', { maxTouchPoints: 5 });
	const marks: string[] = [];
	const ctx = {
		setTransform() {},
		clearRect() {},
		beginPath() {},
		stroke() {},
		fill() {},
		arc: (x: number) => marks.push('dot ' + x),
		moveTo: (x: number) => marks.push('from ' + x),
		lineTo: (x: number) => marks.push('to ' + x)
	};
	const editor = mount(canvas as unknown as HTMLCanvasElement, '', vi.fn(), vi.fn());
	function pen(
		type: string,
		x: number,
		id = 1,
		target: EventTarget = canvas,
		samples: number[] = []
	) {
		const event = Object.assign(new Event('pointer' + type, { cancelable: true }), {
			pointerId: id,
			pointerType: 'pen',
			button: 0,
			clientX: x,
			clientY: 30,
			getCoalescedEvents: () => samples.map((p) => ({ clientX: p, clientY: 30, timeStamp: p }))
		});
		Object.defineProperty(event, 'timeStamp', { value: x });
		target.dispatchEvent(event);
	}
	return { canvas, editor, marks, outside, pen };
}
afterEach(() => {
	vi.unstubAllGlobals();
});

describe('handwriting input', () => {
	it('finishes an uncaptured pen outside the canvas and ignores other pointers', () => {
		const { editor, marks, outside, pen } = board();
		pen('down', 10);
		pen('move', 13);
		pen('up', 25, 2, outside);
		expect(editor.busy()).toBe(true);
		pen('up', 1800, 1, outside);
		expect(editor.busy()).toBe(false);
		pen('down', 40, 2);
		pen('up', 40, 2);
		editor.destroy();
		expect(marks).toEqual(['dot 10', 'from 10', 'to 13', 'dot 40']);
	});
	it.each([1, 2])('keeps the next stroke separate after a missing up, id %i', (id) => {
		const { editor, marks, pen } = board();
		pen('down', 10);
		pen('down', 80, id);
		pen('move', 85, id);
		pen('up', 85, id);
		expect(editor.busy()).toBe(false);
		editor.destroy();
		expect(marks).toEqual(['dot 10', 'dot 80', 'from 80', 'to 85']);
	});
	it('keeps the new tip of a move without replaying earlier raw points', () => {
		const { editor, marks, pen } = board();
		pen('down', 10);
		pen('rawupdate', 15);
		pen('move', 20, 1, undefined, [12, 15, 18]);
		pen('up', 20);
		editor.destroy();
		expect(marks).toEqual(['dot 10', 'from 10', 'to 15', 'from 15', 'to 18', 'to 20']);
	});
	it('suppresses only stylus touch gestures on the mounted paper', () => {
		const { editor, canvas, outside } = board();
		function touch(target: EventTarget, touchType: string) {
			return target.dispatchEvent(
				Object.assign(new Event('touchstart', { cancelable: true }), {
					changedTouches: [{ touchType }]
				})
			);
		}
		expect(touch(canvas, 'stylus')).toBe(false);
		expect(touch(canvas, 'direct')).toBe(true);
		expect(touch(outside, 'stylus')).toBe(true);
		editor.destroy();
		expect(touch(canvas, 'stylus')).toBe(true);
	});
});
