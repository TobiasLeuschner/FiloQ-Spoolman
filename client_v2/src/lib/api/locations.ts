import { getJson, patchJson } from './http';
import type { Extra, ExtraPatch } from '$lib/types';

// A location is identified by its name (/api/v1/location/{name}); its extra field
// definitions are those of /field/location.

export async function getLocationExtra(name: string): Promise<Extra> {
	const location = await getJson<{ name: string; extra: Extra }>(`/location/${encodeURIComponent(name)}`);
	return location.extra;
}

export async function saveLocationExtra(name: string, extra: ExtraPatch): Promise<void> {
	await patchJson(`/location/${encodeURIComponent(name)}`, { extra });
}

/** A location with its stable id, which survives a rename (see /location-id). */
export interface LocationRef {
	id: number;
	name: string;
}

/** Every location in use, with its id. Numbers any location that has none yet. */
export async function getLocationIds(signal?: AbortSignal): Promise<LocationRef[]> {
	return getJson<LocationRef[]>('/location-id', {}, signal);
}

/** The location with this id, for a scanned location label. */
export async function getLocationById(id: number, signal?: AbortSignal): Promise<LocationRef> {
	return getJson<LocationRef>(`/location-id/${id}`, {}, signal);
}
