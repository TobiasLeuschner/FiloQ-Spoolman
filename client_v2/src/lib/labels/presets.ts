import type { LabelBinding } from './template';
import {
	DEFAULT_LAYOUT,
	DEFAULT_LOCATION_TEXT,
	DEFAULT_SPOOL_TEXT,
	labelKind,
	newDesign,
	setDesignKind,
	type LabelDesign,
	type LabelElement,
	type LabelKind
} from './types';

// Ready-made designs for common thermal label sizes. Thermal printers print one
// colour, so these use pure black only: no filament-colour swatch (it would come
// out as a grey dither) and no centre logo in the QR (same reason, and the code
// scans more reliably without it). Each preset prints one label per page at
// 203 dpi, the native density of most thermal label printers.
//
// The layout is computed from the size rather than drawn per preset, so every
// size gets the same structure scaled to fit: QR on the left, text on the right,
// and on roomier labels a couple of extra lines (diameter, temperatures).
//
// Location presets label a shelf, box or printer instead of a spool: the QR (the
// location's stable id) and the name as large as it fits, nothing else.

export interface LabelPreset {
	/** Stable id, e.g. `thermal-50x30`. */
	id: string;
	/** Label size in mm, as it reads (width × height). */
	w: number;
	h: number;
	/** Where the size is commonly found, shown next to it in the picker. */
	note?: string;
	/** What the design labels. Defaults to spools. */
	kind?: 'spool' | 'location';
}

/** The sizes on offer, smallest first. */
export const THERMAL_PRESETS: LabelPreset[] = [
	{ id: 'thermal-25x25', w: 25, h: 25 },
	{ id: 'thermal-30x20', w: 30, h: 20 },
	{ id: 'thermal-40x20', w: 40, h: 20 },
	{ id: 'thermal-40x30', w: 40, h: 30 },
	{ id: 'thermal-50x25', w: 50, h: 25 },
	{ id: 'thermal-50x30', w: 50, h: 30 },
	{ id: 'thermal-57x32', w: 57, h: 32, note: '2.25 × 1.25″' },
	{ id: 'thermal-62x29', w: 62, h: 29, note: 'Brother DK-11209' },
	{ id: 'thermal-60x40', w: 60, h: 40 },
	{ id: 'thermal-76x51', w: 76, h: 51, note: '3 × 2″' },
	{ id: 'thermal-100x50', w: 100, h: 50 },
	{ id: 'thermal-102x51', w: 102, h: 51, note: '4 × 2″' }
];

/** Location label sizes: a shelf edge takes a long strip, a box a bigger label. */
export const LOCATION_PRESETS: LabelPreset[] = [
	{ id: 'location-25x25', w: 25, h: 25 },
	{ id: 'location-40x20', w: 40, h: 20 },
	{ id: 'location-50x25', w: 50, h: 25 },
	{ id: 'location-50x30', w: 50, h: 30 },
	{ id: 'location-62x29', w: 62, h: 29, note: 'Brother DK-11209' },
	{ id: 'location-60x40', w: 60, h: 40 },
	{ id: 'location-76x51', w: 76, h: 51, note: '3 × 2″' },
	{ id: 'location-102x51', w: 102, h: 51, note: '4 × 2″' }
].map((p) => ({ ...p, kind: 'location' as const }));

/** Native density of most thermal label printers. */
const THERMAL_DPI = 203;
const BLACK = '#000000';

/** Round to 0.1 mm so the inspector shows tidy numbers. */
const r = (v: number) => Math.round(v * 10) / 10;

type TextOpts = { size: number; bold?: boolean; wrap?: boolean; align?: 'left' | 'center' | 'right' };

function text(id: string, x: number, y: number, w: number, template: string, o: TextOpts): LabelElement {
	return {
		id,
		type: 'text',
		x: r(x),
		y: r(y),
		w: r(w),
		fontSize: r(o.size),
		bold: o.bold ?? false,
		align: o.align ?? 'left',
		color: BLACK,
		wrap: o.wrap ?? false,
		template
	};
}

function qr(id: string, x: number, y: number, size: number): LabelElement {
	return { id, type: 'qr', x: r(x), y: r(y), size: r(size), ec: 'H', encoding: 'scheme', logo: false };
}

/** Elements for a label of the given size; ids are prefixed with `id`. */
export function thermalElements(id: string, w: number, h: number): LabelElement[] {
	const pad = Math.max(1.2, Math.min(w, h) * 0.05);
	const gap = pad;
	// Text size follows the label height: no smaller than a 203 dpi head prints
	// legibly, no larger than reads well next to the QR on a big label.
	const base = Math.min(5.5, Math.max(2, h * 0.1));

	// Small, squarish labels: no room for a text column, so the QR fills the top
	// and one centred line sits underneath it.
	if (w / h < 1.35 && w <= 30) {
		const line = base * 1.1;
		const size = Math.min(w - 2 * pad, h - 2 * pad - line - gap / 2);
		return [
			qr(`${id}-qr`, (w - size) / 2, pad, size),
			text(`${id}-meta`, pad, h - pad - line, w - 2 * pad, DEFAULT_SPOOL_TEXT, {
				size: base,
				bold: true,
				align: 'center'
			})
		];
	}

	// Everything else: QR on the left, as tall as the label allows but never more
	// than half its width, and a text column beside it.
	const size = Math.min(h - 2 * pad, w * 0.5);
	const qrY = (h - size) / 2;
	const tx = pad + size + gap;
	const tw = w - tx - pad;
	const meta = h - pad - base * 1.1;
	const els: LabelElement[] = [qr(`${id}-qr`, pad, qrY, size)];

	// Narrow column: just the name and the material · id line.
	if (tw < 14) {
		els.push(
			text(`${id}-name`, tx, pad, tw, '{filament.name}', { size: base, bold: true, wrap: true }),
			text(`${id}-meta`, tx, meta, tw, DEFAULT_SPOOL_TEXT, { size: base * 0.9 })
		);
		return els;
	}

	els.push(
		text(`${id}-vendor`, tx, pad, tw, '{{vendor.name}}', { size: base * 0.85 }),
		text(`${id}-name`, tx, pad + base * 1.3, tw, '{filament.name}', {
			size: base * 1.25,
			bold: true,
			wrap: true
		}),
		text(`${id}-meta`, tx, meta, tw, DEFAULT_SPOOL_TEXT, { size: base })
	);

	// Extra lines fill the gap above the material line on labels with room for
	// them. Only facts that stay true for the life of the spool: remaining weight or
	// location would be out of date soon after printing. Each line is a conditional
	// block, so a missing value prints nothing rather than "?".
	const extras: [string, string][] = [];
	if (h >= 28 && tw >= 20) extras.push(['diameter', '{{filament.diameter} mm}']);
	if (h >= 38 && tw >= 20) extras.unshift(['temps', '{{filament.nozzleTemp} °C}{ / {filament.bedTemp} °C}']);
	// The longest extra ("215 °C / 60 °C") runs to about eight times its font
	// size, so a narrow column shrinks these lines rather than clipping them.
	const extraSize = Math.min(base * 0.85, tw / 8);
	const step = base * 1.4;
	extras.forEach(([key, template], i) => {
		const y = meta - step * (extras.length - i);
		els.push(text(`${id}-${key}`, tx, y, tw, template, { size: extraSize }));
	});
	return els;
}

/**
 * Elements for a location label of the given size: the QR and the location's
 * name, as large as the label allows. Ids are prefixed with `id`.
 */
export function locationElements(id: string, w: number, h: number): LabelElement[] {
	const pad = Math.max(1.2, Math.min(w, h) * 0.05);
	const gap = pad;

	// Small, squarish labels: QR on top, the name centred underneath on one line.
	if (w / h < 1.35 && w <= 30) {
		const size = Math.max(2, h * 0.12);
		const line = size * 1.1;
		const qrSize = Math.min(w - 2 * pad, h - 2 * pad - line - gap / 2);
		return [
			qr(`${id}-qr`, (w - qrSize) / 2, pad, qrSize),
			text(`${id}-name`, pad, h - pad - line, w - 2 * pad, DEFAULT_LOCATION_TEXT, {
				size,
				bold: true,
				align: 'center'
			})
		];
	}

	// QR on the left, the name beside it. Room for two lines of the name, so a
	// "Dry Box 3" or "Shelf B / top" wraps rather than shrinking. On a big label
	// the QR takes a bit over a third of the width: it scans just as well, and the
	// name is what is read from across the room.
	const qrSize = Math.min(h - 2 * pad, w * 0.4);
	const tx = pad + qrSize + gap;
	const tw = w - tx - pad;
	// About eight characters a line at this size; bounded by what two lines can
	// take in the height, and never so big a label reads like a poster.
	const size = Math.max(2.5, Math.min(tw / 5, (h - 2 * pad) / 2.6, 12));
	// A one-line name sits in the middle of the label; a second line still fits.
	const y = Math.max(pad, Math.min(h / 2 - size * 0.6, h - pad - size * 2.3));
	return [
		qr(`${id}-qr`, pad, (h - qrSize) / 2, qrSize),
		text(`${id}-name`, tx, y, tw, DEFAULT_LOCATION_TEXT, { size, bold: true, wrap: true })
	];
}

/** A fresh design for a preset, ready to print on a thermal label printer. */
export function presetDesign(id: string, preset: LabelPreset, name: string): LabelDesign {
	const location = preset.kind === 'location';
	return {
		id,
		name,
		kind: location ? 'location' : 'spool',
		label: { w: preset.w, h: preset.h },
		layout: { ...structuredClone(DEFAULT_LAYOUT), mode: 'label', dpi: THERMAL_DPI },
		elements: location ? locationElements(id, preset.w, preset.h) : thermalElements(id, preset.w, preset.h)
	};
}

/**
 * A made-up spool for previewing presets in the picker, so each tile shows how a
 * real label fills the space rather than a row of `{placeholder}` tags.
 */
export const SAMPLE_BINDING: LabelBinding = {
	vendor: { id: '1', name: 'Prusament', emptyWeight: 200, comment: '', registeredLabel: '', extra: {} },
	filament: {
		id: '12',
		vendorId: '1',
		name: 'Galaxy Black',
		material: 'PLA',
		colors: ['#1d1d1f'],
		diameter: 1.75,
		density: 1.24,
		nozzleTemp: 215,
		bedTemp: 60,
		weight: 1000,
		price: 25,
		comment: '',
		registeredLabel: '',
		tags: [],
		extra: {}
	},
	spool: {
		id: 42,
		filamentId: '12',
		unused: false,
		remaining: 640,
		initial: 1000,
		usedWeight: 360,
		location: 'Shelf A',
		lot: '',
		firstUsedLabel: '',
		lastUsedLabel: '',
		registeredLabel: '',
		archived: false,
		comment: '',
		tags: [],
		extra: {}
	}
};

/** A made-up location for previewing location presets in the picker. */
export const SAMPLE_LOCATION_BINDING: LabelBinding = { location: { id: 7, name: 'Shelf A' } };

// --- Switching a design between spool/filament and location labels ----------

/** The elements without their ids, in a key order that doesn't depend on edits. */
function shape(elements: LabelElement[]): string {
	return JSON.stringify(
		elements.map((el) => {
			const rest: Record<string, unknown> = { ...el };
			delete rest.id;
			return Object.fromEntries(Object.entries(rest).sort(([a], [b]) => a.localeCompare(b)));
		})
	);
}

/** Generated elements for `kind`, as a design of this size and id would get them. */
function generated(design: LabelDesign, base: LabelElement[], kind: LabelKind): LabelElement[] {
	const d: LabelDesign = { ...design, kind: 'spool', elements: structuredClone(base) };
	setDesignKind(d, kind);
	return d.elements;
}

/** The spool layouts a design of this size could still be untouched from. */
function spoolLayouts(design: LabelDesign): LabelElement[][] {
	const { w, h } = design.label;
	const layouts = [thermalElements(design.id, w, h)];
	const fresh = newDesign(design.id);
	if (fresh.label.w === w && fresh.label.h === h) layouts.push(fresh.elements);
	return layouts;
}

/** Whether a design is a thermal print setup (label mode at the thermal density). */
function isThermal(design: LabelDesign): boolean {
	return design.layout.mode === 'label' && design.layout.dpi === THERMAL_DPI;
}

/**
 * Switch a design's label kind. A spool and a location label have nothing in
 * common but the QR, so a design that is still exactly as it was generated (the
 * default design or a preset, at its current size) is laid out afresh for the
 * new kind: a location label gets the QR and its name, and back again the spool
 * layout returns. A design the user has changed keeps its elements; only its
 * default text lines are retargeted (see setDesignKind).
 */
export function switchDesignKind(design: LabelDesign, kind: LabelKind): void {
	const from = labelKind(design);
	if (from === kind) return;
	const toLocation = kind === 'location';
	if (toLocation !== (from === 'location')) {
		const current = shape(design.elements);
		const { w, h } = design.label;
		if (toLocation) {
			const untouched = spoolLayouts(design).some((base) => shape(generated(design, base, from)) === current);
			if (untouched) {
				design.kind = kind;
				design.elements = locationElements(design.id, w, h);
				return;
			}
		} else if (shape(locationElements(design.id, w, h)) === current) {
			const fresh = newDesign(design.id);
			const sameAsDefault = fresh.label.w === w && fresh.label.h === h && !isThermal(design);
			design.elements = generated(
				design,
				sameAsDefault ? fresh.elements : thermalElements(design.id, w, h),
				kind
			);
			design.kind = kind;
			return;
		}
	}
	setDesignKind(design, kind);
}
