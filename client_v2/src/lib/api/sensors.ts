import { deleteResource, getJson, patchJson, postJson } from './http';

// Sensors (/api/v1/sensor): humidity and temperature read by the server from Home Assistant or
// an HTTP/JSON endpoint, assigned to a location or a single spool. Sources and assignments are
// for administrators; their credentials are write-only (the server says whether a token is set
// and which headers exist, never their values). Everyone who can read sees the assignments
// with their latest values and the climate history.

export type SourceKind = 'home_assistant' | 'http';

export interface Source {
	id: number;
	name: string;
	kind: SourceKind;
	url: string;
	header_names: string[];
	token_set: boolean;
	secrets_readable: boolean;
	created: string;
	last_success?: string | null;
	last_error?: string | null;
	last_error_at?: string | null;
}

export interface SourceInput {
	name: string;
	kind: SourceKind;
	url: string;
	token?: string | null;
	headers?: Record<string, string> | null;
}

export interface SensorRef {
	entity: string;
	path?: string | null;
	fahrenheit?: boolean;
}

export interface Binding {
	id: number;
	source_id: number;
	source_name?: string | null;
	location_id?: number | null;
	location?: string | null;
	spool_id?: number | null;
	humidity?: SensorRef | null;
	temperature?: SensorRef | null;
	max_humidity?: number | null;
	limit: number;
	last_humidity?: number | null;
	last_temperature?: number | null;
	last_read?: string | null;
	too_humid: boolean;
	last_error?: string | null;
	last_error_at?: string | null;
}

export interface BindingInput {
	source_id: number;
	location?: string | null;
	spool_id?: number | null;
	humidity: SensorRef | null;
	temperature: SensorRef | null;
	max_humidity: number | null;
}

export interface TestResult {
	ok: boolean;
	error?: string | null;
	kind?: string | null;
}

export interface HaEntity {
	entity_id: string;
	name: string;
	state: string;
	unit?: string | null;
	metric: 'humidity' | 'temperature';
}

export interface ClimatePoint {
	at: string;
	humidity?: number | null;
	temperature?: number | null;
}

export interface ClimateHistory {
	binding_id?: number | null;
	limit: number;
	since: string;
	points: ClimatePoint[];
}

export const sources = (signal?: AbortSignal) => getJson<Source[]>('/sensor/sources', {}, signal);
export const createSource = (s: SourceInput) => postJson<Source>('/sensor/sources', s);
export const updateSource = (id: number, s: Partial<SourceInput>) =>
	patchJson<Source>(`/sensor/sources/${id}`, s);
export const deleteSource = (id: number) => deleteResource(`/sensor/sources/${id}`);
export const testSource = (id: number) => postJson<TestResult>(`/sensor/sources/${id}/test`, {});
export const testUnsaved = (s: SourceInput) => postJson<TestResult>('/sensor/sources/test', s);
export const entities = (id: number, signal?: AbortSignal) =>
	getJson<HaEntity[]>(`/sensor/sources/${id}/entities`, {}, signal);

export const bindings = (signal?: AbortSignal) => getJson<Binding[]>('/sensor/bindings', {}, signal);
export const createBinding = (b: BindingInput) => postJson<Binding>('/sensor/bindings', b);
export const updateBinding = (id: number, b: Partial<BindingInput>) =>
	patchJson<Binding>(`/sensor/bindings/${id}`, b);
export const deleteBinding = (id: number) => deleteResource(`/sensor/bindings/${id}`);
export const readNow = () =>
	postJson<{ bindings: Binding[]; spools_written: number; locations_written: number }>('/sensor/read', {});

export const history = (bindingId: number, hours: number, signal?: AbortSignal) =>
	getJson<ClimateHistory>('/sensor/history', { binding_id: bindingId, hours }, signal);
