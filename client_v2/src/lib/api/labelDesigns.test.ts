import { describe, expect, it } from 'vitest';
import { normalize, parseDesigns } from './labelDesigns';
import { DEFAULT_LAYOUT, newDesign, type LabelDesign } from '$lib/labels/types';

const stored = (value: unknown, is_set = true) => ({ value: JSON.stringify(value), is_set, type: 'array' });

describe('parseDesigns', () => {
	it('reads an unset setting as no designs', () => {
		expect(parseDesigns(undefined)).toEqual([]);
		expect(parseDesigns(stored([], false))).toEqual([]);
	});

	it('throws on a stored value that is not a list, rather than reading it as empty', () => {
		expect(() => parseDesigns({ value: '{oops', is_set: true, type: 'array' })).toThrow();
		expect(() => parseDesigns(stored({ not: 'a list' }))).toThrow();
	});
});

describe('normalize', () => {
	it('keeps every layout value a design already has', () => {
		const d = newDesign('x');
		d.layout = { ...d.layout, mode: 'sheet', dpi: 600, rotate: 90, offset: { x: -3, y: 2 }, copies: 4 };
		expect(normalize(structuredClone(d))).toEqual(d);
	});

	it('fills in layout fields an older design lacks, and only those', () => {
		const d = newDesign('x');
		const old = { ...d, layout: { ...d.layout, dpi: 600 } } as LabelDesign;
		delete (old.layout as Partial<LabelDesign['layout']>).rotate;
		delete (old.layout as Partial<LabelDesign['layout']>).offset;
		const n = normalize(old);
		expect(n.layout.dpi).toBe(600);
		expect(n.layout.rotate).toBe(DEFAULT_LAYOUT.rotate);
		expect(n.layout.offset).toEqual(DEFAULT_LAYOUT.offset);
		expect(n.elements).toEqual(d.elements);
	});
});
