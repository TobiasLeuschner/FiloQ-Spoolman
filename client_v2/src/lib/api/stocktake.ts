import { API_BASE } from './config';
import { deleteJson, deleteResource, getJson, patchJson, postJson } from './http';

// Stocktakes (/api/v1/stocktake): checking that the spools the database lists are where
// it says, and weigh what it says. The server keeps the stocktake, so counting can be
// interrupted, picked up on another device, and looked back on. See
// spoolman/database/stocktake.py for the flow.
//
// Kept in the API's own snake_case: these objects are shown, not cached or merged
// into the library store, so mapping them would be ceremony.

export type StocktakeStatus = 'open' | 'finished' | 'cancelled';
export type ItemStatus = 'pending' | 'found' | 'missing';
export type ItemAction = 'keep' | 'archive' | 'clear_location' | 'move';
export type MissingAction = 'keep' | 'archive' | 'clear_location';

/**
 * The conditions offered for a spool. The server takes any short string; `new` is the
 * one it acts on: a sealed spool that is not weighed counts as full.
 */
export const CONDITIONS = ['new', 'ok', 'damp', 'needs_drying', 'damaged', 'tangled'] as const;
export const CONDITION_NEW = 'new';

export interface StocktakeItem {
	id: number;
	spool_id?: number;
	spool_label?: string;
	expected: boolean;
	expected_location?: string;
	expected_weight?: number;
	expected_value?: number;
	/** What the spool should weigh on the scale, empty spool included. */
	expected_gross_weight?: number;
	status: ItemStatus;
	counted?: string;
	counted_by?: string;
	found_location?: string;
	measured_gross_weight?: number;
	measured_weight?: number;
	weight_deviation?: number;
	weight_deviates: boolean;
	misplaced: boolean;
	condition?: string;
	note?: string;
	action?: ItemAction;
	apply_weight?: boolean;
	applied: string[];
}

export interface StocktakeSummary {
	expected: number;
	found: number;
	pending: number;
	missing: number;
	misplaced: number;
	unexpected: number;
	weighed: number;
	weight_deviations: number;
	expected_weight: number;
	found_weight: number;
	expected_value: number;
	found_value: number;
}

export interface Stocktake {
	id: number;
	created: string;
	finished?: string;
	status: StocktakeStatus;
	/** Absent for "every location". The empty string is "no location". */
	locations?: string[];
	comment?: string;
	weight_tolerance: number;
	created_by?: string;
	finished_by?: string;
	summary: StocktakeSummary;
	/** Absent in lists. */
	items?: StocktakeItem[];
}

export interface LocationDue {
	location: string;
	spool_count: number;
	last_stocktake: string | null;
	last_stocktake_id: number | null;
	interval_days: number;
	next_due: string | null;
	due: boolean;
	open_stocktake_id: number | null;
}

export interface CountInput {
	spool_id?: number;
	tag_uid?: string;
	location?: string;
	gross_weight?: number;
	condition?: string;
	note?: string;
}

export type ItemPatch = Partial<{
	found_location: string;
	gross_weight: number | null;
	condition: string | null;
	note: string | null;
	action: ItemAction | null;
	apply_weight: boolean | null;
}>;

export interface FinishInput {
	missing_action: MissingAction;
	move_misplaced: boolean;
	apply_weights: boolean;
}

export function listStocktakes(status?: StocktakeStatus, signal?: AbortSignal): Promise<Stocktake[]> {
	return getJson<Stocktake[]>('/stocktake', { status }, signal);
}

export function getStocktake(id: number, signal?: AbortSignal): Promise<Stocktake> {
	return getJson<Stocktake>(`/stocktake/${id}`, {}, signal);
}

export function listDue(signal?: AbortSignal): Promise<LocationDue[]> {
	return getJson<LocationDue[]>('/stocktake/due', {}, signal);
}

export function startStocktake(input: {
	locations: string[] | null;
	comment?: string;
	weight_tolerance?: number;
}): Promise<Stocktake> {
	return postJson<Stocktake>('/stocktake', input);
}

export function countSpool(id: number, input: CountInput): Promise<StocktakeItem> {
	return postJson<StocktakeItem>(`/stocktake/${id}/count`, input);
}

export function updateItem(id: number, itemId: number, patch: ItemPatch): Promise<StocktakeItem> {
	return patchJson<StocktakeItem>(`/stocktake/${id}/item/${itemId}`, patch);
}

export function uncountItem(id: number, itemId: number): Promise<unknown> {
	return deleteJson(`/stocktake/${id}/item/${itemId}/count`);
}

export function finishStocktake(id: number, input: FinishInput): Promise<Stocktake> {
	return postJson<Stocktake>(`/stocktake/${id}/finish`, input);
}

export function cancelStocktake(id: number): Promise<Stocktake> {
	return postJson<Stocktake>(`/stocktake/${id}/cancel`, {});
}

export function deleteStocktake(id: number): Promise<void> {
	return deleteResource(`/stocktake/${id}`);
}

/** Where the CSV report downloads from. A plain link: the session cookie goes along. */
export function exportUrl(id: number): string {
	return `${API_BASE}/stocktake/${id}/export.csv`;
}
