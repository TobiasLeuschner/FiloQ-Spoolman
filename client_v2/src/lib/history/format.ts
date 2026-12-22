// How history entries read: shared by one spool's history (SpoolHistory) and the
// history of all spools (routes/history), so an entry says the same thing in both.

import type { HistoryEvent } from '$lib/api/history';
import { keyPart } from '$lib/utils/messageKey';
import { dateLocale } from '$lib/utils/datetime';
import { weightAuto } from '$lib/utils/format';
import * as m from '$lib/paraglide/messages';

/** The sources the server records, in the order the filter lists them. */
export const KNOWN_SOURCES = [
	'web',
	'filoq-app',
	'api',
	'moonraker',
	'octoprint',
	'home-assistant',
	'scale',
	'stocktake',
	'import',
	'bulk',
	'restore',
	'system'
];

const messages = m as unknown as Record<string, (() => string) | undefined>;

export const eventLabel = (type: string) => messages[`history.event.${keyPart(type)}`]?.() ?? type;
export const categoryLabel = (cat: string) => messages[`history.category.${keyPart(cat)}`]?.() ?? cat;
export const sourceLabel = (src: string) => messages[`history.source.${src}`]?.() ?? src;

function show(value: unknown): string {
	if (value === null || value === undefined || value === '') return '—';
	if (typeof value === 'number') return String(Math.round(value * 100) / 100);
	if (typeof value === 'object') return JSON.stringify(value);
	return String(value);
}

function signed(g: number): string {
	const rounded = Math.round(g * 10) / 10;
	return (rounded > 0 ? '+' : rounded < 0 ? '−' : '±') + weightAuto(Math.abs(rounded));
}

export function money(value: number, cur: string): string {
	try {
		return new Intl.NumberFormat(dateLocale(), { style: 'currency', currency: cur }).format(value);
	} catch {
		return `${value.toFixed(2)} ${cur}`;
	}
}

/** What changed, in a few words; empty when the event's name says it all. */
export function detail(ev: HistoryEvent): string {
	if (ev.category === 'consumption' && ev.consumed != null) {
		return m['history.detail.consumed']({ amount: weightAuto(ev.consumed) });
	}
	if (ev.weight_delta != null && ev.weight_delta !== 0) {
		return m['history.detail.weight']({ delta: signed(ev.weight_delta) });
	}
	if (ev.field) {
		return m['history.detail.changed']({
			field: ev.field,
			from: show(ev.old_value),
			to: show(ev.new_value)
		});
	}
	return '';
}

export function actor(ev: HistoryEvent): string {
	if (ev.actor_kind === 'apikey' && ev.actor_name) return m['history.actor.apikey']({ name: ev.actor_name });
	if (ev.actor_name) return ev.actor_name;
	return '';
}

/** A calendar day from a date input as the UTC instant its local midnight is. */
export function dayStart(ymd: string, plusDays = 0): string | undefined {
	if (!ymd) return undefined;
	const [y, mo, d] = ymd.split('-').map(Number);
	if (!y || !mo || !d) return undefined;
	return new Date(y, mo - 1, d + plusDays).toISOString();
}
