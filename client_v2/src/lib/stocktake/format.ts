import { resolve } from '$app/paths';
import * as m from '$lib/paraglide/messages';

// Display helpers shared by the stocktake views.

/** A location's name, or "No location" for the empty string spools without one share. */
export function locationLabel(location: string | null | undefined): string {
	return location ? location : m['stocktake.noLocation']();
}

/** What a stocktake covers: its locations, or "All locations". */
export function scopeLabel(locations: string[] | undefined | null): string {
	if (!locations) return m['stocktake.scopeAll']();
	return locations.map(locationLabel).join(', ');
}

/** The page of one stocktake. A query parameter, so the route can be prerendered. */
export function stocktakeHref(id: number): string {
	return `${resolve('/stocktake')}?id=${id}`;
}

/** Grams, rounded for display. */
export function grams(value: number | null | undefined): string {
	if (value === null || value === undefined) return '—';
	return `${Math.round(value).toLocaleString()} g`;
}

/** A signed deviation in grams, e.g. "+12 g" / "−40 g". */
export function signedGrams(value: number | null | undefined): string {
	if (value === null || value === undefined) return '—';
	const rounded = Math.round(value);
	if (rounded === 0) return '±0 g';
	return `${rounded > 0 ? '+' : '−'}${Math.abs(rounded).toLocaleString()} g`;
}
