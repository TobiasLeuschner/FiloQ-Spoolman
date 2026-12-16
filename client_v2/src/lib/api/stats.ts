import { API_BASE } from './config';
import { getJson, type QueryParams } from './http';

// Statistics (/api/v1/stats): computed on the server from the spools and their recorded
// history. Amounts of money always come per currency: they are never added up across
// currencies, because the server knows no exchange rates.

export const GROUPS = ['material', 'vendor', 'color', 'printer', 'location', 'filament', 'source'] as const;
export type Group = (typeof GROUPS)[number];
export type Granularity = 'day' | 'week' | 'month' | 'year';

export type Money = Record<string, number>;

export interface DataQuality {
	history_since?: string | null;
	partial?: boolean | null;
	spools_without_price?: number | null;
	spools_without_weight?: number | null;
	unvalued_consumption?: number | null;
	consumption_without_printer?: number | null;
}

export interface InventoryStats {
	currency: string;
	active_spools: number;
	archived_spools: number;
	remaining_weight: number;
	initial_weight: number;
	used_weight: number;
	stock_value: Money;
	purchase_cost: Money;
	average_price_per_kg: Money;
	nearly_empty_spools: number;
	empty_spools: number;
	unused_spools: number;
	low_threshold: number;
	data_quality: DataQuality;
}

export interface Bucket {
	consumed: number;
	cost: Money;
	events: number;
	unvalued: number;
}

export interface SeriesPoint extends Bucket {
	period: string;
	start: string;
	groups: Record<string, number>;
}

export interface GroupEntry extends Bucket {
	key: string;
	label: string;
	share: number;
}

export interface FilamentEntry extends Bucket {
	filament_id: number;
	label: string;
}

export interface ConsumptionStats extends Bucket {
	date_from: string;
	date_to: string;
	granularity: Granularity;
	time_zone: string;
	group_by?: Group | null;
	average_per_day?: number | null;
	average_per_month?: number | null;
	series: SeriesPoint[];
	groups: GroupEntry[];
	top_filaments: FilamentEntry[];
	least_used_filaments: FilamentEntry[];
	previous?: (Bucket & { date_from: string; date_to: string; partial: boolean }) | null;
	data_quality: DataQuality;
}

export interface StockPoint {
	period: string;
	start: string;
	remaining_weight?: number | null;
	value?: Money | null;
}

export interface StockStats {
	date_from: string;
	date_to: string;
	granularity: Granularity;
	currency: string;
	series: StockPoint[];
	data_quality: DataQuality;
}

export interface StatsFilters {
	material?: string;
	vendor_id?: string;
	location?: string;
	printer?: string;
}

export interface StatsRange {
	date_from: string;
	date_to: string;
	granularity: Granularity;
	tz: string;
}

function filterParams(f: StatsFilters): QueryParams {
	return {
		material: f.material || undefined,
		vendor_id: f.vendor_id || undefined,
		location: f.location || undefined,
		printer: f.printer || undefined
	};
}

export function fetchInventory(f: StatsFilters, signal?: AbortSignal): Promise<InventoryStats> {
	// The printer filter only applies to consumption; inventory would reject nothing but ignore it.
	return getJson<InventoryStats>('/stats/inventory', { ...filterParams(f), printer: undefined }, signal);
}

export function fetchConsumption(
	f: StatsFilters,
	r: StatsRange,
	groupBy: Group,
	compare: boolean,
	signal?: AbortSignal
): Promise<ConsumptionStats> {
	return getJson<ConsumptionStats>(
		'/stats/consumption',
		{ ...filterParams(f), ...r, group_by: groupBy, compare: String(compare) },
		signal
	);
}

export function fetchStock(f: StatsFilters, r: StatsRange, signal?: AbortSignal): Promise<StockStats> {
	return getJson<StockStats>('/stats/stock', { ...filterParams(f), ...r, printer: undefined }, signal);
}

export type Report = 'consumption' | 'groups' | 'stock' | 'spool-values' | 'inventory';

export function exportUrl(report: Report, f: StatsFilters, r: StatsRange, groupBy: Group): string {
	const usp = new URLSearchParams();
	const params: QueryParams = { ...filterParams(f), ...r, report, group_by: groupBy };
	for (const [k, v] of Object.entries(params))
		if (v !== undefined && v !== null && v !== '') usp.append(k, String(v));
	return `${API_BASE}/stats/export?${usp.toString()}`;
}
