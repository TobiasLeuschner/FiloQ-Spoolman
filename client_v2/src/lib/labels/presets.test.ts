import { describe, expect, it } from 'vitest';
import { LOCATION_PRESETS, SAMPLE_LOCATION_BINDING, THERMAL_PRESETS, presetDesign } from './presets';
import { DEFAULT_LOCATION_TEXT, DEFAULT_SPOOL_TEXT, setDesignKind, DEFAULT_FILAMENT_TEXT } from './types';

describe('thermal presets', () => {
	it('have unique ids', () => {
		const ids = THERMAL_PRESETS.map((p) => p.id);
		expect(new Set(ids).size).toBe(ids.length);
	});

	for (const preset of THERMAL_PRESETS) {
		describe(`${preset.w}×${preset.h}`, () => {
			const d = presetDesign('t', preset, 'name');

			it('prints one label per page at 203 dpi', () => {
				expect(d.label).toEqual({ w: preset.w, h: preset.h });
				expect(d.layout.mode).toBe('label');
				expect(d.layout.dpi).toBe(203);
			});

			it('uses black only: no swatch, no logo, black text', () => {
				for (const el of d.elements) {
					expect(el.type).not.toBe('swatch');
					if (el.type === 'qr') expect(el.logo).toBe(false);
					if (el.type === 'text') expect(el.color).toBe('#000000');
				}
			});

			it('keeps every element on the label', () => {
				for (const el of d.elements) {
					expect(el.x).toBeGreaterThanOrEqual(0);
					expect(el.y).toBeGreaterThanOrEqual(0);
					if (el.type === 'qr') {
						expect(el.x + el.size).toBeLessThanOrEqual(preset.w + 0.05);
						expect(el.y + el.size).toBeLessThanOrEqual(preset.h + 0.05);
					}
					if (el.type === 'text') {
						expect(el.x + el.w).toBeLessThanOrEqual(preset.w + 0.05);
						expect(el.y + el.fontSize).toBeLessThanOrEqual(preset.h + 0.05);
						// Below ~1.7 mm a 203 dpi head no longer prints readable text.
						expect(el.fontSize).toBeGreaterThanOrEqual(1.7);
					}
				}
			});

			it('has a QR code and the material · id line', () => {
				expect(d.elements.some((e) => e.type === 'qr')).toBe(true);
				expect(d.elements.some((e) => e.type === 'text' && e.template === DEFAULT_SPOOL_TEXT)).toBe(true);
			});
		});
	}

	it('retargets the id line when switched to a filament label', () => {
		const d = presetDesign('t', THERMAL_PRESETS[0], 'name');
		setDesignKind(d, 'filament');
		expect(d.elements.some((e) => e.type === 'text' && e.template === DEFAULT_FILAMENT_TEXT)).toBe(true);
	});
});

describe('location presets', () => {
	it('have unique ids, distinct from the spool presets', () => {
		const ids = [...THERMAL_PRESETS, ...LOCATION_PRESETS].map((p) => p.id);
		expect(new Set(ids).size).toBe(ids.length);
	});

	for (const preset of LOCATION_PRESETS) {
		describe(`${preset.w}×${preset.h}`, () => {
			const d = presetDesign('t', preset, 'name');

			it('is a location label for a thermal printer', () => {
				expect(d.kind).toBe('location');
				expect(d.layout.mode).toBe('label');
				expect(d.layout.dpi).toBe(203);
			});

			it('holds only a logo-free QR and the name, in black', () => {
				expect(d.elements.map((e) => e.type).sort()).toEqual(['qr', 'text']);
				for (const el of d.elements) {
					if (el.type === 'qr') expect(el.logo).toBe(false);
					if (el.type === 'text') {
						expect(el.template).toBe(DEFAULT_LOCATION_TEXT);
						expect(el.color).toBe('#000000');
						expect(el.bold).toBe(true);
					}
				}
			});

			it('keeps the QR and the name on the label', () => {
				for (const el of d.elements) {
					expect(el.x).toBeGreaterThanOrEqual(0);
					expect(el.y).toBeGreaterThanOrEqual(0);
					if (el.type === 'qr') {
						expect(el.x + el.size).toBeLessThanOrEqual(preset.w + 0.05);
						expect(el.y + el.size).toBeLessThanOrEqual(preset.h + 0.05);
					}
					if (el.type === 'text') {
						expect(el.x + el.w).toBeLessThanOrEqual(preset.w + 0.05);
						// A wrapping name gets two lines' room; a single line one.
						const lines = el.wrap ? 2 : 1;
						expect(el.y + lines * el.fontSize * 1.15).toBeLessThanOrEqual(preset.h + 0.05);
						expect(el.fontSize).toBeGreaterThanOrEqual(2);
					}
				}
			});
		});
	}

	it('previews with a sample location', () => {
		expect(SAMPLE_LOCATION_BINDING.location?.name).toBeTruthy();
	});
});
