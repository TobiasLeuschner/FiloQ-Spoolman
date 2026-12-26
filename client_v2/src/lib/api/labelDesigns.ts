import { getJson } from './http';
import { parseSetting, setSetting, type SettingResponse } from './settings';
import { DEFAULT_LAYOUT, type LabelDesign } from '$lib/labels/types';

// Label designs are stored as a JSON array in the `label_designs` server setting
// (registered in spoolman/settings.py), mirroring how v1 stored `print_presets`.

// Designs created before the print layout became per-design lack a `layout`;
// backfill it (and any newly-added layout fields) from the defaults on load.
// Only fields a design lacks are filled in: a value it already has, even one
// that equals a default, is never replaced.
export function normalize(design: LabelDesign): LabelDesign {
	return { ...design, layout: { ...DEFAULT_LAYOUT, ...design.layout } };
}

/**
 * Parse the stored designs. Throws rather than falling back to an empty list when
 * the setting holds something that isn't a list of designs: every save writes
 * the whole list back, so treating unreadable data as "no designs" would let the
 * next save wipe out every design the user has configured.
 */
export function parseDesigns(s: SettingResponse | undefined): LabelDesign[] {
	if (!s || !s.is_set || s.value === '') return [];
	const value: unknown = JSON.parse(s.value);
	if (!Array.isArray(value)) throw new Error('label_designs is not a list');
	return (value as LabelDesign[]).map(normalize);
}

/**
 * Load the designs and report whether the setting has ever been written.
 * `isSet === false` means a fresh install (or a user who never opened the v1
 * designer), which is the signal to attempt a one-time import of v1 presets.
 */
export async function getDesignsSetting(): Promise<{ designs: LabelDesign[]; isSet: boolean }> {
	const s = await getJson<SettingResponse>('/setting/label_designs');
	return { designs: parseDesigns(s), isSet: s?.is_set ?? false };
}

export async function saveDesigns(designs: LabelDesign[]): Promise<void> {
	await setSetting('label_designs', designs);
}

/**
 * The id of the default design (`label_default_design`), or null when none is
 * chosen. A server without the setting yet answers with an error: that, too,
 * means none, so the labels still work against it.
 */
export async function getDefaultDesignId(): Promise<string | null> {
	try {
		const s = await getJson<SettingResponse>('/setting/label_default_design');
		const id = parseSetting<unknown>(s, '');
		return typeof id === 'string' && id !== '' ? id : null;
	} catch {
		return null;
	}
}

export async function saveDefaultDesignId(id: string | null): Promise<void> {
	await setSetting('label_default_design', id ?? '');
}
