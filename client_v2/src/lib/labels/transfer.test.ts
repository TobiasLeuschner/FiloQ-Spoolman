import { describe, expect, it } from 'vitest';
import { DEFAULT_LAYOUT, newDesign, type LabelDesign } from './types';
import {
	TRANSFER_FORMAT,
	TRANSFER_VERSION,
	TransferError,
	parseTransfer,
	prepareImport,
	serializeDesigns,
	transferFileName,
	uniqueName,
	withoutId
} from './transfer';

function design(id: string, name: string): LabelDesign {
	return { ...newDesign(id), name };
}

function code(fn: () => unknown): string | undefined {
	try {
		fn();
	} catch (e) {
		if (e instanceof TransferError) return e.code;
		throw e;
	}
	return undefined;
}

describe('label design transfer', () => {
	it('round-trips designs without their ids', () => {
		const designs = [design('a', 'Shelf'), { ...design('b', 'Thermal'), kind: 'filament' as const }];
		const text = serializeDesigns(designs, '0.33.0', new Date('2026-01-02T03:04:05Z'));
		const file = JSON.parse(text);
		expect(file).toMatchObject({ format: TRANSFER_FORMAT, version: TRANSFER_VERSION, app: '0.33.0' });
		expect(file.designs[0]).not.toHaveProperty('id');

		const { designs: back, skipped } = parseTransfer(text);
		expect(skipped).toBe(0);
		expect(back).toEqual(designs.map(withoutId));
	});

	it('accepts a bare list and a single design', () => {
		const d = design('a', 'Shelf');
		expect(parseTransfer(JSON.stringify([d])).designs).toHaveLength(1);
		expect(parseTransfer(JSON.stringify(d)).designs[0].name).toBe('Shelf');
	});

	it('skips entries that are not designs and keeps the rest', () => {
		const good = design('a', 'Shelf');
		const badElement = { ...design('b', 'Bad'), elements: [{ id: 'e', type: 'image', x: 0, y: 0 }] };
		const badSize = { ...design('c', 'Zero'), label: { w: 0, h: 10 } };
		const badKind = { ...design('d', 'Kind'), kind: 'printer' };
		const { designs, skipped } = parseTransfer(
			JSON.stringify({
				format: TRANSFER_FORMAT,
				version: 1,
				designs: [good, badElement, badSize, badKind, 'x']
			})
		);
		expect(designs.map((d) => d.name)).toEqual(['Shelf']);
		expect(skipped).toBe(4);
	});

	it('rejects files it cannot use', () => {
		expect(code(() => parseTransfer('not json'))).toBe('notJson');
		expect(code(() => parseTransfer('{"hello":1}'))).toBe('notDesigns');
		expect(code(() => parseTransfer('[]'))).toBe('empty');
		expect(code(() => parseTransfer('[{"name":"x"}]'))).toBe('notDesigns');
		expect(
			code(() => parseTransfer(JSON.stringify({ format: TRANSFER_FORMAT, version: 99, designs: [] })))
		).toBe('newerVersion');
	});

	it('names a design that has none', () => {
		const rest: Partial<LabelDesign> = withoutId(design('a', ''));
		delete rest.name;
		expect(parseTransfer(JSON.stringify([rest])).designs[0].name).toBe('Imported design');
	});

	it('picks free names, case-insensitively', () => {
		expect(uniqueName('Shelf', ['Other'])).toBe('Shelf');
		expect(uniqueName('Shelf', ['shelf'])).toBe('Shelf (2)');
		expect(uniqueName('Shelf', ['Shelf', 'Shelf (2)'])).toBe('Shelf (3)');
	});

	it('prepares imports with fresh ids, free names and a full layout', () => {
		const existing = [design('a', 'Shelf')];
		const incoming: Partial<LabelDesign> = withoutId(design('a', 'Shelf'));
		delete incoming.layout;
		let n = 0;
		const out = prepareImport(
			[incoming as Omit<LabelDesign, 'id'>, incoming as Omit<LabelDesign, 'id'>],
			existing,
			() => `new-${++n}`
		);
		expect(out.map((d) => [d.id, d.name])).toEqual([
			['new-1', 'Shelf (2)'],
			['new-2', 'Shelf (3)']
		]);
		expect(out[0].layout).toEqual(DEFAULT_LAYOUT);
		expect(existing).toEqual([design('a', 'Shelf')]);
	});

	it('builds safe file names', () => {
		expect(transferFileName([{ name: 'Thermal 50×30 / Bambu' }])).toBe(
			'Thermal-50x30-Bambu.filoq-labels.json'
		);
		expect(transferFileName([{ name: 'Regal Küche' }])).toBe('Regal-Kuche.filoq-labels.json');
		expect(transferFileName([{ name: '***' }])).toBe('label-design.filoq-labels.json');
		expect(transferFileName([{ name: 'a' }, { name: 'b' }])).toBe('label-designs.filoq-labels.json');
	});
});
