import {
	getDefaultDesignId,
	getDesignsSetting,
	saveDefaultDesignId,
	saveDesigns
} from '$lib/api/labelDesigns';
import { importV1Presets } from '$lib/labels/migrateV1';
import { newDesign, type LabelDesign } from '$lib/labels/types';
import { presetDesign, type LabelPreset } from '$lib/labels/presets';
import { prepareImport, type TransferDesign } from '$lib/labels/transfer';

// Reactive, server-backed collection of label designs. Mirrors the pattern in
// settings.svelte.ts: a singleton runes class loaded once, mutations persisted
// to the `label_designs` setting.

function uid(): string {
	return typeof crypto !== 'undefined' && crypto.randomUUID
		? crypto.randomUUID()
		: `d-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

class LabelDesigns {
	designs = $state<LabelDesign[]>([]);
	/** The chosen default design's id; it may name a design deleted since. */
	defaultId = $state<string | null>(null);
	loaded = $state(false);

	/** The default design, if one is chosen and still exists. */
	get defaultDesign(): LabelDesign | null {
		return this.designs.find((d) => d.id === this.defaultId) ?? null;
	}

	/** Make a design the default, or clear the default with null. */
	async setDefault(id: string | null): Promise<void> {
		await saveDefaultDesignId(id);
		this.defaultId = id;
	}

	/** The load in progress, shared by everyone who asks for it meanwhile. */
	private loading: Promise<void> | null = null;

	/**
	 * Load the designs and the default, once. A change made while this runs waits
	 * for it (see update), so the list loaded here can't replace a design created
	 * meanwhile, such as one made with "New" on a page that is still loading.
	 */
	load(): Promise<void> {
		if (this.loaded) return Promise.resolve();
		this.loading ??= this.read().finally(() => (this.loading = null));
		return this.loading;
	}

	private async read(): Promise<void> {
		try {
			const [{ designs, isSet }, defaultId] = await Promise.all([getDesignsSetting(), getDefaultDesignId()]);
			this.defaultId = defaultId;
			// First run (setting never written): pull the v1 client's print presets
			// across so upgrading users keep their labels. Only persist when there was
			// something to import, so a genuinely new user still starts empty.
			if (!isSet) {
				const imported = await importV1Presets();
				if (imported.length > 0) {
					this.designs = imported;
					await this.persist();
				} else {
					this.designs = designs;
				}
			} else {
				this.designs = designs;
			}
		} catch (e) {
			console.error('Failed to load label designs', e);
		} finally {
			this.loaded = true;
		}
	}

	private async persist(): Promise<void> {
		await saveDesigns($state.snapshot(this.designs) as LabelDesign[]);
	}

	/**
	 * Apply one change to the designs as the server has them now, then write the
	 * result. The whole list is stored as one setting, so writing this tab's copy
	 * would put back whatever it last loaded: a design added or edited in another
	 * tab or on another device since then would be overwritten. Re-reading first
	 * means a change only ever touches the design it is about. If the stored list
	 * can't be read, this throws before anything is written.
	 */
	private async update(change: (designs: LabelDesign[]) => LabelDesign[]): Promise<void> {
		if (this.loading) await this.loading;
		const { designs } = await getDesignsSetting();
		const next = change(designs);
		await saveDesigns(next);
		this.designs = next;
	}

	/**
	 * Create and persist a fresh design; returns it. With a preset the design is
	 * that thermal label size, named `name`; without one it is the default design.
	 */
	async create(preset?: { preset: LabelPreset; name: string }): Promise<LabelDesign> {
		const id = uid();
		const design = preset ? presetDesign(id, preset.preset, preset.name) : newDesign(id);
		await this.update((designs) => [...designs, design]);
		return design;
	}

	/** Insert or replace a design by id, then persist. */
	async save(design: LabelDesign): Promise<void> {
		await this.update((designs) =>
			designs.some((d) => d.id === design.id)
				? designs.map((d) => (d.id === design.id ? design : d))
				: [...designs, design]
		);
	}

	/** Duplicate a design under a new id/name; returns the copy. */
	async duplicate(id: string): Promise<LabelDesign | undefined> {
		let copy: LabelDesign | undefined;
		await this.update((designs) => {
			const src = designs.find((d) => d.id === id);
			if (!src) return designs;
			copy = { ...structuredClone(src), id: uid(), name: `${src.name} copy` };
			return [...designs, copy];
		});
		return copy;
	}

	/**
	 * Add designs read from an import file; returns them as stored. They are only
	 * ever appended: each gets a new id, and a name already in use (checked against
	 * the list as the server has it now) gets a number added, so no configured
	 * design is touched.
	 */
	async importDesigns(incoming: TransferDesign[]): Promise<LabelDesign[]> {
		let added: LabelDesign[] = [];
		await this.update((designs) => {
			added = prepareImport(incoming, designs, uid);
			return [...designs, ...added];
		});
		return added;
	}

	async remove(id: string): Promise<void> {
		await this.update((designs) => designs.filter((d) => d.id !== id));
	}
}

export const labelDesigns = new LabelDesigns();
