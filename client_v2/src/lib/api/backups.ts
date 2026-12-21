import { API_BASE } from './config';
import { deleteResource, getJson, getList, postBytes, postJson, putJson } from './http';

// Backups (/api/v1/backups), for administrators. A backup is one .fqbak file holding every
// table; a restore replaces all data with it in one transaction, after a safety backup.

export interface Backup {
	id: number;
	created: string;
	kind: 'manual' | 'scheduled' | 'pre_restore' | 'uploaded';
	status: 'running' | 'success' | 'failed';
	filename?: string | null;
	size?: number | null;
	sha256?: string | null;
	encrypted: boolean;
	app_version?: string | null;
	schema_revision?: string | null;
	counts?: Record<string, number> | null;
	targets?: Record<string, string> | null;
	error?: string | null;
	note?: string | null;
	local: boolean;
}

export interface S3Config {
	endpoint: string;
	bucket: string;
	region: string;
	prefix: string;
	path_style: boolean;
}

export interface WebDavConfig {
	url: string;
	username: string;
}

export interface FtpConfig {
	host: string;
	port: number;
	username: string;
	folder: string;
	/** tls: explicit FTPS. plain: unencrypted, password included. */
	security: 'tls' | 'plain';
	verify_tls: boolean;
}

/** The remote targets a backup can be uploaded to and fetched from. */
export type RemoteTarget = 's3' | 'webdav' | 'ftp';

export interface BackupConfig {
	schedule: 'off' | 'hourly' | 'daily' | 'weekly';
	time: string;
	weekday: number;
	keep_count: number;
	keep_days: number;
	compression: number;
	encrypt: boolean;
	upload_to: RemoteTarget[];
	s3: S3Config | null;
	webdav: WebDavConfig | null;
	ftp: FtpConfig | null;
}

export interface ConfigResponse {
	config: BackupConfig;
	secrets_set: { passphrase: boolean; s3: string[]; webdav: string[]; ftp: string[] };
	local_folder: string;
}

export interface SecretsPatch {
	passphrase?: string | null;
	s3?: { access_key?: string | null; secret_key?: string | null };
	webdav?: { password?: string | null };
	ftp?: { password?: string | null };
}

export interface Inspection {
	created?: string | null;
	app_version?: string | null;
	schema_revision?: string | null;
	database?: string | null;
	encrypted: boolean;
	signature: 'this_instance' | 'other' | 'unsigned' | string;
	compatible: boolean;
	problems: string[];
	warnings: string[];
	tables: { name: string; backup_rows: number; current_rows: number }[];
}

export interface RestoreResult {
	restored_from: number;
	safety_backup: number;
	counts: Record<string, number>;
	warnings: string[];
}

export interface RemoteFile {
	name: string;
	size?: number | null;
	modified?: string | null;
}

export const status = (signal?: AbortSignal) =>
	getJson<{ maintenance?: string | null; backup_running: boolean }>('/backups/status', {}, signal);
export const getConfig = (signal?: AbortSignal) => getJson<ConfigResponse>('/backups/config', {}, signal);
export const saveConfig = (config: Partial<BackupConfig>, secrets: SecretsPatch) =>
	putJson<ConfigResponse>('/backups/config', { config, secrets });
/** Tests the given settings (not saved yet); empty credentials fall back to the stored ones. */
export const testTarget = (name: RemoteTarget, config?: object, secrets: Record<string, string> = {}) =>
	postJson<{ ok: boolean; error?: string | null }>(
		`/backups/targets/${name}/test`,
		config ? { config, secrets } : {}
	);

export async function list(limit: number, offset: number, signal?: AbortSignal) {
	const page = await getList('/backups', { limit, offset }, signal);
	return { items: page.items as Backup[], total: page.total };
}
export const create = (note: string | null) => postJson<Backup>('/backups', { note: note || null });
export const remove = (id: number, remote: boolean) =>
	deleteResource(`/backups/${id}${remote ? '?remote=true' : ''}`);
export const downloadUrl = (id: number) => `${API_BASE}/backups/${id}/download`;
export const upload = (file: File) => postBytes<Backup>('/backups/upload', file, { filename: file.name });
export const remoteList = (name: RemoteTarget, signal?: AbortSignal) =>
	getJson<RemoteFile[]>(`/backups/remote/${name}`, {}, signal);
export const remoteFetch = (name: RemoteTarget, file: string) =>
	postJson<Backup>(`/backups/remote/${name}/fetch`, { name: file });
export const inspect = (id: number, passphrase: string | null) =>
	postJson<Inspection>(`/backups/${id}/inspect`, { passphrase: passphrase || null });
export const restore = (id: number, passphrase: string | null) =>
	postJson<RestoreResult>(`/backups/${id}/restore`, { confirm: true, passphrase: passphrase || null });
