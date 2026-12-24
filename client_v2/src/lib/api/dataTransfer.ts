import { API_BASE } from './config';
import { getJson, getList, postJson, type QueryParams } from './http';

// CSV import (/api/v1/import), exports (/api/v1/export) and bulk changes (/api/v1/bulk).
// Files travel as base64 inside JSON: the server takes no multipart uploads.

export type ImportEntity = 'spool' | 'filament' | 'vendor' | 'location';
export const IMPORT_ENTITIES: ImportEntity[] = ['spool', 'filament', 'vendor', 'location'];

export interface ImportTarget {
	key: string;
	label: string;
	kind: string;
	options: string[];
	aliases: string[];
}

export interface ImportOptions {
	entity: ImportEntity;
	filename?: string;
	mapping?: Record<string, string> | null;
	delimiter: string;
	encoding: string;
	number_format: 'auto' | 'de' | 'en';
	date_format: 'auto' | 'dmy' | 'mdy' | 'ymd';
	weight_unit: 'g' | 'kg';
	time_zone: string;
	on_existing: 'skip' | 'update' | 'create';
	create_missing: boolean;
	skip_invalid: boolean;
}

export interface ImportRow {
	line: number;
	action: 'create' | 'update' | 'unchanged' | 'skip' | 'error';
	entity_id?: number | string | null;
	label?: string | null;
	changes: Record<string, [unknown, unknown]>;
	errors: string[];
	warnings: string[];
}

export interface ImportResult {
	entity: string;
	encoding: string;
	delimiter: string;
	number_format: string;
	headers: string[];
	mapping: Record<string, string>;
	ignored_columns: string[];
	total_rows: number;
	summary: Record<string, number>;
	references_created: Record<string, number>;
	rows: ImportRow[];
	rows_truncated: boolean;
	applied: boolean;
	batch_id?: number | null;
}

export interface ImportBatch {
	id: number;
	created: string;
	entity: string;
	filename?: string | null;
	actor_name?: string | null;
	status: 'applied' | 'reverted';
	reverted?: string | null;
	summary: Record<string, unknown>;
	options: Record<string, unknown>;
}

/** File bytes → base64, in chunks so a 10 MB file does not blow the argument limit. */
export function toBase64(bytes: Uint8Array): string {
	let binary = '';
	const CHUNK = 0x8000;
	for (let i = 0; i < bytes.length; i += CHUNK) {
		binary += String.fromCharCode(...bytes.subarray(i, i + CHUNK));
	}
	return btoa(binary);
}

export const targets = (entity: ImportEntity, signal?: AbortSignal) =>
	getJson<ImportTarget[]>('/import/targets', { entity }, signal);

export function templateUrl(entity: ImportEntity, delimiter: 'comma' | 'semicolon' | 'tab'): string {
	return `${API_BASE}/import/template?entity=${entity}&delimiter=${delimiter}&bom=true`;
}

export const preview = (content: string, options: ImportOptions) =>
	postJson<ImportResult>('/import/preview', { ...options, content });

export const run = (content: string, options: ImportOptions) =>
	postJson<ImportResult>('/import', { ...options, content });

export async function batches(
	limit: number,
	offset: number,
	signal?: AbortSignal
): Promise<{ items: ImportBatch[]; total: number }> {
	const page = await getList('/import/batches', { limit, offset }, signal);
	return { items: page.items as ImportBatch[], total: page.total };
}

export const revert = (id: number) => postJson<ImportBatch>(`/import/batches/${id}/revert`, {});

// --- export -----------------------------------------------------------------------

export type ExportKind = 'spools' | 'filaments' | 'vendors' | 'locations';
export type Delimiter = 'comma' | 'semicolon' | 'tab';

/** An API URL to download from, with the empty parameters left out. */
export function downloadUrl(path: string, params: QueryParams): string {
	const usp = new URLSearchParams();
	for (const [k, v] of Object.entries(params)) {
		if (v !== undefined && v !== null && v !== '') usp.append(k, String(v));
	}
	return `${API_BASE}${path}?${usp.toString()}`;
}

export function exportUrl(kind: ExportKind, params: QueryParams): string {
	return downloadUrl(`/export/${kind}`, { fmt: 'csv', ...params });
}

// --- bulk -------------------------------------------------------------------------

export type SpoolAction = 'update' | 'archive' | 'unarchive' | 'delete';

export interface BulkItem {
	id: number;
	label?: string | null;
	changes: Record<string, [unknown, unknown]>;
	error?: string | null;
}

export interface BulkResult {
	entity: string;
	action: string;
	dry_run: boolean;
	applied: boolean;
	matched: number;
	changed: number;
	unchanged: number;
	missing: number[];
	failed: BulkItem[];
	items: BulkItem[];
	batch_id?: string | null;
}

export interface SpoolBulkData {
	filament_id?: number | null;
	location?: string | null;
	price?: number | null;
	initial_weight?: number | null;
	spool_weight?: number | null;
	lot_nr?: string | null;
	comment?: string | null;
	extra?: Record<string, string | null> | null;
}

export const bulkSpools = (ids: number[], action: SpoolAction, data: SpoolBulkData | null, dryRun: boolean) =>
	postJson<BulkResult>('/bulk/spool', { ids, action, data, dry_run: dryRun });
