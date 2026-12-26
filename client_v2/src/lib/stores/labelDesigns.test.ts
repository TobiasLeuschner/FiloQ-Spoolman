import { beforeEach, describe, expect, it, vi } from 'vitest';
import { newDesign, type LabelDesign } from '$lib/labels/types';
import { THERMAL_PRESETS } from '$lib/labels/presets';
import { withoutId } from '$lib/labels/transfer';

// An in-memory stand-in for the `label_designs` setting. `unreadable` makes the
// next read fail, the way an unparseable stored value does.
const server = vi.hoisted(() => ({
	designs: [] as LabelDesign[],
	isSet: true,
	unreadable: false,
	writes: 0,
	defaultId: null as string | null,
	// Makes the next read answer late, the way a slow server does.
	slowNextRead: false
}));

vi.mock('$lib/api/labelDesigns', async (importOriginal) => ({
	normalize: (await importOriginal<typeof import('$lib/api/labelDesigns')>()).normalize,
	getDesignsSetting: async () => {
		if (server.unreadable) throw new Error('label_designs is not a list');
		const read = structuredClone(server.designs);
		if (server.slowNextRead) {
			server.slowNextRead = false;
			await new Promise((r) => setTimeout(r, 20));
			return { designs: read, isSet: server.isSet };
		}
		return { designs: structuredClone(server.designs), isSet: server.isSet };
	},
	saveDesigns: async (designs: LabelDesign[]) => {
		server.writes++;
		server.designs = structuredClone(designs);
	},
	getDefaultDesignId: async () => server.defaultId,
	saveDefaultDesignId: async (id: string | null) => {
		server.defaultId = id;
	}
}));
vi.mock('$lib/labels/migrateV1', () => ({ importV1Presets: async () => [] }));

const { labelDesigns } = await import('./labelDesigns.svelte');

function design(id: string, name: string): LabelDesign {
	return { ...newDesign(id), name };
}

const names = () => server.designs.map((d) => d.name);

describe('label designs store', () => {
	beforeEach(async () => {
		server.designs = [design('a', 'Shelf labels'), design('b', 'Thermal 50×30')];
		server.isSet = true;
		server.unreadable = false;
		server.writes = 0;
		server.defaultId = null;
		server.slowNextRead = false;
		labelDesigns.loaded = false;
		await labelDesigns.load();
	});

	it('keeps a design added elsewhere when creating one', async () => {
		server.designs.push(design('c', 'Made on another device'));
		await labelDesigns.create({ preset: THERMAL_PRESETS[0], name: 'New' });
		expect(names()).toEqual(['Shelf labels', 'Thermal 50×30', 'Made on another device', 'New']);
	});

	it('keeps an edit made elsewhere to another design when saving one', async () => {
		server.designs[1] = { ...server.designs[1], label: { w: 62, h: 29 } };
		await labelDesigns.save({ ...labelDesigns.designs[0], name: 'Shelf labels v2' });
		expect(names()).toEqual(['Shelf labels v2', 'Thermal 50×30']);
		expect(server.designs[1].label).toEqual({ w: 62, h: 29 });
	});

	it('keeps the other designs when duplicating and deleting', async () => {
		server.designs.push(design('c', 'Made on another device'));
		await labelDesigns.duplicate('a');
		await labelDesigns.remove('b');
		expect(names()).toEqual(['Shelf labels', 'Made on another device', 'Shelf labels copy']);
	});

	it('writes nothing when the stored designs cannot be read', async () => {
		server.unreadable = true;
		await expect(labelDesigns.create()).rejects.toThrow();
		await expect(labelDesigns.save(design('a', 'x'))).rejects.toThrow();
		await expect(labelDesigns.remove('a')).rejects.toThrow();
		await expect(labelDesigns.importDesigns([design('x', 'Imported')])).rejects.toThrow();
		expect(server.writes).toBe(0);
		expect(names()).toEqual(['Shelf labels', 'Thermal 50×30']);
	});

	it('only adds imported designs, under new ids and free names', async () => {
		const before = structuredClone(server.designs);
		server.designs.push(design('c', 'Made on another device'));
		const incoming = withoutId({ ...design('a', 'Shelf labels'), label: { w: 10, h: 10 } });
		const added = await labelDesigns.importDesigns([incoming, incoming]);
		expect(names()).toEqual([
			'Shelf labels',
			'Thermal 50×30',
			'Made on another device',
			'Shelf labels (2)',
			'Shelf labels (3)'
		]);
		// The designs that were there are byte-for-byte unchanged.
		expect(server.designs.slice(0, 2)).toEqual(before);
		const ids = server.designs.map((d) => d.id);
		expect(new Set(ids).size).toBe(ids.length);
		expect(added.map((d) => d.id)).not.toContain('a');
		expect(labelDesigns.designs).toHaveLength(5);
	});

	it('chooses a default without writing the designs', async () => {
		const before = structuredClone(server.designs);
		await labelDesigns.setDefault('b');
		expect(server.defaultId).toBe('b');
		expect(labelDesigns.defaultDesign?.name).toBe('Thermal 50×30');
		expect(server.writes).toBe(0);
		expect(server.designs).toEqual(before);
	});

	it('reads the default on load and ignores one whose design is gone', async () => {
		server.defaultId = 'gone';
		labelDesigns.loaded = false;
		await labelDesigns.load();
		expect(labelDesigns.defaultId).toBe('gone');
		expect(labelDesigns.defaultDesign).toBeNull();
	});

	it('keeps a design created while the designs are still loading', async () => {
		labelDesigns.loaded = false;
		server.slowNextRead = true;
		const loading = labelDesigns.load();
		const created = await labelDesigns.create({ preset: THERMAL_PRESETS[0], name: 'Made during load' });
		await loading;
		expect(labelDesigns.designs.map((d) => d.id)).toContain(created.id);
		expect(names()).toEqual(['Shelf labels', 'Thermal 50×30', 'Made during load']);
	});

	it('reads the designs once for callers that ask at the same time', async () => {
		labelDesigns.loaded = false;
		await Promise.all([labelDesigns.load(), labelDesigns.load()]);
		expect(labelDesigns.designs).toHaveLength(2);
	});
});
