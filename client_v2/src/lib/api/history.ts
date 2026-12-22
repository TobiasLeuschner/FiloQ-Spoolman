import { API_BASE } from './config';
import { getJson, getList, patchJson, postJson, type QueryParams } from './http';

// Spool history (/api/v1/spool/{id}/history, and /api/v1/history for all spools): what
// happened to a spool, recorded by the server as it happens. Kept in the API's snake_case: entries are shown, never cached
// in the library store. See spoolman/database/spool_event.py for how entries are made.

export const CATEGORIES = [
	'consumption',
	'correction',
	'stocktake',
	'refill',
	'movement',
	'master_data',
	'lifecycle',
	'tag',
	'drying',
	'note'
] as const;
export type Category = (typeof CATEGORIES)[number];

/** The kinds of entry a person may add by hand. Everything else the server records itself. */
export const MANUAL_EVENTS = ['dried', 'note'] as const;
export type ManualEvent = (typeof MANUAL_EVENTS)[number];

export interface HistoryEvent {
	id: number;
	date: string;
	date_end?: string | null;
	spool_id?: number | null;
	spool_label?: string | null;
	filament_id?: number | null;
	event_type: string;
	category: string;
	field?: string | null;
	old_value?: unknown;
	new_value?: unknown;
	weight_delta?: number | null;
	consumed?: number | null;
	cost?: number | null;
	currency?: string | null;
	remaining_weight?: number | null;
	location?: string | null;
	source: string;
	actor_kind?: string | null;
	actor_name?: string | null;
	client?: string | null;
	printer?: string | null;
	job?: string | null;
	comment?: string | null;
}

export interface WeightPoint {
	date: string;
	remaining_weight: number;
}

export interface HistorySummary {
	spool_id: number;
	/** When recording started for this spool; null when it predates nothing. */
	history_since?: string | null;
	/** False when the spool existed before the history was recorded. */
	complete: boolean;
	event_count: number;
	first_event?: string | null;
	last_event?: string | null;
	consumed: number;
	consumed_per_day?: number | null;
	weight_change_by_category: Record<string, number>;
	consumed_by_source: Record<string, number>;
	consumed_by_printer: Record<string, number>;
	consumed_cost: Record<string, number>;
	weight_series: WeightPoint[];
}

export interface HistoryFilters {
	category?: string;
	source?: string;
	date_from?: string;
	date_to?: string;
}

export interface HistoryPage {
	items: HistoryEvent[];
	total: number;
}

function filterParams(filters: HistoryFilters): QueryParams {
	return {
		category: filters.category || undefined,
		source: filters.source || undefined,
		date_from: filters.date_from || undefined,
		date_to: filters.date_to || undefined
	};
}

export async function fetchHistory(
	spoolId: string | number,
	filters: HistoryFilters,
	limit: number,
	offset: number,
	signal?: AbortSignal
): Promise<HistoryPage> {
	const page = await getList(
		`/spool/${spoolId}/history`,
		{ ...filterParams(filters), order: 'desc', limit, offset },
		signal
	);
	return { items: page.items as HistoryEvent[], total: page.total };
}

/** Entries of all spools, newest first, including those of deleted spools (spool_id null). */
export async function fetchAllHistory(
	filters: HistoryFilters,
	limit: number,
	offset: number,
	signal?: AbortSignal
): Promise<HistoryPage> {
	const page = await getList('/history', { ...filterParams(filters), order: 'desc', limit, offset }, signal);
	return { items: page.items as HistoryEvent[], total: page.total };
}

export function fetchSummary(spoolId: string | number, signal?: AbortSignal): Promise<HistorySummary> {
	return getJson<HistorySummary>(`/spool/${spoolId}/history/summary`, {}, signal);
}

export function addEntry(
	spoolId: string | number,
	eventType: ManualEvent,
	comment: string | null,
	date?: string
): Promise<HistoryEvent> {
	return postJson<HistoryEvent>(`/spool/${spoolId}/history`, {
		event_type: eventType,
		comment: comment || null,
		...(date ? { date } : {})
	});
}

export function setComment(eventId: number, comment: string | null): Promise<HistoryEvent> {
	return patchJson<HistoryEvent>(`/history/${eventId}`, { comment: comment || null });
}

/** A link to the CSV export. A plain download: the session cookie goes with it. */
export function exportUrl(spoolId: string | number, filters: HistoryFilters, delimiter = 'comma'): string {
	const usp = new URLSearchParams();
	for (const [key, value] of Object.entries(filterParams(filters))) {
		if (value !== undefined && value !== null) usp.append(key, String(value));
	}
	usp.append('delimiter', delimiter);
	return `${API_BASE}/spool/${spoolId}/history/export?${usp.toString()}`;
}

/** A link to the CSV export of all spools' history. */
export function exportAllUrl(filters: HistoryFilters, delimiter = 'comma'): string {
	const usp = new URLSearchParams();
	for (const [key, value] of Object.entries(filterParams(filters))) {
		if (value !== undefined && value !== null) usp.append(key, String(value));
	}
	usp.append('delimiter', delimiter);
	return `${API_BASE}/history/export?${usp.toString()}`;
}
