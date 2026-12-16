import { getLocale } from '$lib/paraglide/runtime';
import { deleteResource, getJson, getList, patchJson, postJson, putJson } from './http';

// Notifications (/api/v1/notification): the in-app inbox, per-user preferences, thresholds
// and, for administrators, the delivery channels. Secrets of a channel are write-only:
// the server reports which are set, never their values.

export type Severity = 'info' | 'warning' | 'error';
export const SEVERITIES: Severity[] = ['info', 'warning', 'error'];

export interface Delivery {
	id: number;
	channel_id: number;
	channel_name?: string | null;
	status: string;
	attempts: number;
	next_attempt?: string | null;
	last_error?: string | null;
	created: string;
	sent?: string | null;
}

export interface Notification {
	id: number;
	created: string;
	event_type: string;
	severity: Severity;
	title: string;
	message: string;
	active: boolean;
	resolved?: string | null;
	entity_type?: string | null;
	entity_id?: number | null;
	data: Record<string, unknown>;
	read: boolean;
	deliveries?: Delivery[] | null;
}

export interface Summary {
	unread: number;
	active: number;
	unread_by_severity: Record<string, number>;
}

export interface EventInfo {
	name: string;
	severity: Severity;
	condition: boolean;
	enabled: boolean;
}

export interface ProviderField {
	key: string;
	kind: 'text' | 'url' | 'number' | 'select' | 'list' | 'password' | 'boolean';
	required: boolean;
	secret: boolean;
	default?: unknown;
	options: string[];
}

export interface Provider {
	name: string;
	fields: ProviderField[];
}

export interface Channel {
	id: number;
	name: string;
	provider: string;
	enabled: boolean;
	config: Record<string, unknown>;
	secrets_set: string[];
	secrets_readable: boolean;
	events?: string[] | null;
	min_severity: Severity;
	mode: 'instant' | 'digest';
	digest_hour: number;
	created: string;
	last_success?: string | null;
	last_error?: string | null;
	last_error_at?: string | null;
	last_digest?: string | null;
}

export interface ChannelInput {
	name: string;
	provider?: string;
	enabled: boolean;
	config: Record<string, unknown>;
	secrets: Record<string, unknown>;
	events: string[] | null;
	min_severity: Severity;
	mode: 'instant' | 'digest';
	digest_hour: number;
}

export interface Threshold {
	id: number;
	scope: 'spool' | 'filament' | 'material';
	scope_key: string;
	low_weight: number;
}

export interface ListFilter {
	unread_only?: boolean;
	active_only?: boolean;
	severity?: string;
	event_type?: string;
	include_deliveries?: boolean;
}

export async function list(
	filter: ListFilter,
	limit: number,
	offset: number,
	signal?: AbortSignal
): Promise<{ items: Notification[]; total: number }> {
	const page = await getList(
		'/notification',
		{
			limit,
			offset,
			unread_only: filter.unread_only ? 'true' : undefined,
			active_only: filter.active_only ? 'true' : undefined,
			severity: filter.severity || undefined,
			event_type: filter.event_type || undefined,
			include_deliveries: filter.include_deliveries ? 'true' : undefined,
			// Titles in the reader's language rather than the one set for sent notifications.
			lang: getLocale()
		},
		signal
	);
	return { items: page.items as Notification[], total: page.total };
}

export const summary = (signal?: AbortSignal) => getJson<Summary>('/notification/summary', {}, signal);
export const markRead = (id: number) => postJson(`/notification/${id}/read`, {});
export const markUnread = (id: number) => postJson(`/notification/${id}/unread`, {});
export const markAllRead = () => postJson('/notification/read-all', {});
export const remove = (id: number) => deleteResource(`/notification/${id}`);
export const evaluate = () =>
	postJson<{ created: number; resolved: number; active: number }>('/notification/evaluate', {});

export const events = (signal?: AbortSignal) => getJson<EventInfo[]>('/notification/events', {}, signal);
export const preferences = (signal?: AbortSignal) =>
	getJson<{ muted_events: string[] }>('/notification/preferences', {}, signal);
export const savePreferences = (muted: string[]) =>
	putJson<{ muted_events: string[] }>('/notification/preferences', { muted_events: muted });

export const thresholds = (signal?: AbortSignal) =>
	getJson<Threshold[]>('/notification/thresholds', {}, signal);
export const saveThreshold = (t: Omit<Threshold, 'id'>) => putJson<Threshold>('/notification/thresholds', t);
export const deleteThreshold = (id: number) => deleteResource(`/notification/thresholds/${id}`);

export const providers = (signal?: AbortSignal) => getJson<Provider[]>('/notification/providers', {}, signal);
export const channels = (signal?: AbortSignal) => getJson<Channel[]>('/notification/channels', {}, signal);
export const createChannel = (c: ChannelInput) => postJson<Channel>('/notification/channels', c);
export const updateChannel = (id: number, c: Partial<ChannelInput>) =>
	patchJson<Channel>(`/notification/channels/${id}`, c);
export const deleteChannel = (id: number) => deleteResource(`/notification/channels/${id}`);
export const testChannel = (id: number) =>
	postJson<{ ok: boolean; error?: string | null }>(`/notification/channels/${id}/test`, {});
