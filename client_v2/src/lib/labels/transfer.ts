// Moving label designs between instances: a design (or all of them) is saved as
// a small JSON file, and such a file can be read back in on any instance.
//
// Importing only ever adds designs. Every imported design gets a fresh id, so it
// can never replace a design that is already configured, and a name that is
// already taken gets a number appended instead of shadowing the existing one.

import { normalize } from '$lib/api/labelDesigns';
import type { LabelDesign, LabelElement, LabelKind } from './types';

/** Marks a file as ours, so the import can tell it apart from any other JSON. */
export const TRANSFER_FORMAT = 'filoq-label-designs';
/** Bumped when the file layout changes in a way older clients can't read. */
export const TRANSFER_VERSION = 1;
export const TRANSFER_EXTENSION = '.filoq-labels.json';

export interface TransferFile {
	format: typeof TRANSFER_FORMAT;
	version: number;
	/** The app version that wrote the file; informational only. */
	app?: string;
	exported?: string;
	designs: TransferDesign[];
}

/** A design as it travels: everything but the id, which belongs to the instance. */
export type TransferDesign = Omit<LabelDesign, 'id'>;

/** Why a file couldn't be read at all, as opposed to single designs being skipped. */
export type TransferErrorCode = 'notJson' | 'notDesigns' | 'newerVersion' | 'empty';

export class TransferError extends Error {
	constructor(readonly code: TransferErrorCode) {
		super(`Label design file rejected: ${code}`);
		this.name = 'TransferError';
	}
}

export interface ParsedTransfer {
	designs: TransferDesign[];
	/** Entries in the file that weren't valid designs and were left out. */
	skipped: number;
}

/** A copy of `design` without its id, as it goes into a file. */
export function withoutId(design: LabelDesign): TransferDesign {
	const copy: Partial<LabelDesign> = structuredClone(design);
	delete copy.id;
	return copy as TransferDesign;
}

/** Build the file contents for `designs`. */
export function serializeDesigns(designs: LabelDesign[], app?: string, now = new Date()): string {
	const file: TransferFile = {
		format: TRANSFER_FORMAT,
		version: TRANSFER_VERSION,
		...(app ? { app } : {}),
		exported: now.toISOString(),
		designs: designs.map(withoutId)
	};
	return JSON.stringify(file, null, 2) + '\n';
}

/** A file name for an export: the design's name for one design, a generic one for several. */
export function transferFileName(designs: Pick<LabelDesign, 'name'>[]): string {
	if (designs.length !== 1) return `label-designs${TRANSFER_EXTENSION}`;
	const base = designs[0].name
		.replace(/×/g, 'x')
		.normalize('NFKD')
		.replace(/\p{M}/gu, '')
		.replace(/[^\w.-]+/g, '-')
		.replace(/-+/g, '-')
		.replace(/^[-.]+|[-.]+$/g, '')
		.slice(0, 60);
	return `${base || 'label-design'}${TRANSFER_EXTENSION}`;
}

/**
 * Read an import file. Accepts our own export format, and also a bare list of
 * designs (the raw `label_designs` setting) or a single design object, so a value
 * copied out of the database or an older backup can be brought in too.
 * Throws {@link TransferError} when nothing in it can be used; entries that
 * aren't valid designs are counted in `skipped` and left out.
 */
export function parseTransfer(text: string): ParsedTransfer {
	let data: unknown;
	try {
		data = JSON.parse(text);
	} catch {
		throw new TransferError('notJson');
	}

	let entries: unknown[];
	if (Array.isArray(data)) {
		entries = data;
	} else if (isObject(data) && data.format === TRANSFER_FORMAT) {
		if (typeof data.version !== 'number' || data.version > TRANSFER_VERSION) {
			throw new TransferError('newerVersion');
		}
		if (!Array.isArray(data.designs)) throw new TransferError('notDesigns');
		entries = data.designs;
	} else if (isObject(data) && 'elements' in data && 'label' in data) {
		entries = [data];
	} else {
		throw new TransferError('notDesigns');
	}

	const designs: TransferDesign[] = [];
	let skipped = 0;
	for (const entry of entries) {
		const design = toDesign(entry);
		if (design) designs.push(design);
		else skipped++;
	}
	if (designs.length === 0) throw new TransferError(skipped > 0 ? 'notDesigns' : 'empty');
	return { designs, skipped };
}

/**
 * `name`, or `name (2)`, `name (3)`, … — the first one not in `taken`. Compared
 * case-insensitively, so "Spool" and "spool" don't end up side by side.
 */
export function uniqueName(name: string, taken: Iterable<string>): string {
	const used = new Set([...taken].map((n) => n.trim().toLowerCase()));
	const base = name.trim();
	if (!used.has(base.toLowerCase())) return base;
	for (let i = 2; ; i++) {
		const candidate = `${base} (${i})`;
		if (!used.has(candidate.toLowerCase())) return candidate;
	}
}

/**
 * Give imported designs fresh ids and names that don't clash with `existing` or
 * with each other. `existing` is never changed.
 */
export function prepareImport(
	incoming: TransferDesign[],
	existing: Pick<LabelDesign, 'name'>[],
	newId: () => string
): LabelDesign[] {
	const taken = existing.map((d) => d.name);
	return incoming.map((d) => {
		const name = uniqueName(d.name, taken);
		taken.push(name);
		return normalize({ ...structuredClone(d), id: newId(), name });
	});
}

// --- Validation -------------------------------------------------------------

const KINDS: readonly LabelKind[] = ['spool', 'filament', 'location'];
const FALLBACK_NAME = 'Imported design';

function isObject(v: unknown): v is Record<string, unknown> {
	return typeof v === 'object' && v !== null && !Array.isArray(v);
}

function isNum(v: unknown): v is number {
	return typeof v === 'number' && Number.isFinite(v);
}

/** Sizes the designer itself could produce: positive and no bigger than a metre. */
function isSize(v: unknown): v is number {
	return isNum(v) && v > 0 && v <= 1000;
}

function isElement(v: unknown): v is LabelElement {
	if (!isObject(v) || typeof v.id !== 'string' || !isNum(v.x) || !isNum(v.y)) return false;
	switch (v.type) {
		case 'qr':
			return isSize(v.size);
		case 'text':
			return isSize(v.w) && isSize(v.fontSize) && typeof v.template === 'string';
		case 'swatch':
		case 'rect':
			return isSize(v.w) && isSize(v.h);
		default:
			return false;
	}
}

/**
 * Check one entry and return it as a design, or `null` when it isn't one. Only
 * what the renderer relies on is checked; anything else (layout fields, element
 * styling) is filled in from the defaults by `normalize` or by the renderer.
 */
function toDesign(entry: unknown): TransferDesign | null {
	if (!isObject(entry)) return null;
	const { label, elements, kind, layout } = entry;
	if (!isObject(label) || !isSize(label.w) || !isSize(label.h)) return null;
	if (!Array.isArray(elements) || !elements.every(isElement)) return null;
	if (kind !== undefined && !KINDS.includes(kind as LabelKind)) return null;
	if (layout !== undefined && !isObject(layout)) return null;

	const name = typeof entry.name === 'string' && entry.name.trim() ? entry.name.trim() : FALLBACK_NAME;
	const design = structuredClone(entry) as Record<string, unknown>;
	delete design.id;
	design.name = name;
	return design as unknown as TransferDesign;
}
