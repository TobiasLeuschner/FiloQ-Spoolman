import { getLocale } from '$lib/paraglide/runtime';
import { deleteResource, getJson, getList, HttpError, patchJson, postJson, putJson } from './http';

// Workflows (/api/v1/workflow): automations the server runs. The building blocks, their texts
// and their settings come from the server's catalog, so this client draws whatever the server
// offers. Editing is for administrators; secrets of credentials are write-only.

/** The language the server renders the catalog in: it knows English and German. */
export function catalogLang(): 'en' | 'de' {
	return getLocale().startsWith('de') ? 'de' : 'en';
}

/** A path with the language the server should write its messages in (problems, refusals). */
function lang(path: string): string {
	return `${path}${path.includes('?') ? '&' : '?'}lang=${catalogLang()}`;
}

export interface Option {
	value: string;
	label: string;
}

export interface ConfigField {
	key: string;
	kind: string;
	label: string;
	required: boolean;
	default: unknown;
	options: Option[];
	help: string | null;
	filter: Record<string, unknown> | null;
	advanced: boolean;
	show_if: Record<string, unknown[]> | null;
}

export interface Preset {
	id: string;
	label: string;
	description: string;
	config: Record<string, unknown>;
}

export interface Block {
	type: string;
	category: string;
	label: string;
	description: string;
	icon: string;
	entity: string | null;
	config: ConfigField[];
	outputs: { key: string; type: string; label: string }[];
	requires: string[];
	device: boolean;
	container: boolean;
	presets: Preset[];
}

export interface Operator {
	id: string;
	label: string;
	types: string[];
	operands: 'none' | 'one' | 'two' | 'list' | 'days';
}

export interface FieldInfo {
	key: string;
	path: string;
	type: string;
	label: string;
	writable: boolean;
	unit: string | null;
	computed: boolean;
	extra: boolean;
	field_type?: string;
	choices?: string[] | null;
	default_value?: unknown;
}

export interface FunctionInfo {
	name: string;
	signature: string;
	description: string;
	category: string;
}

export interface Catalog {
	format_version: number;
	categories: { id: string; label: string }[];
	triggers: Block[];
	actions: Block[];
	operators: Operator[];
	functions: FunctionInfo[];
	fields: Record<string, FieldInfo[]>;
	variables: { path: string; type: string; label: string }[];
	units: Option[];
	limits: { max_steps: number; max_depth: number; max_chain: number; max_loop: number };
	references: {
		workflows: { id: number; name: string; enabled: boolean; callable: boolean }[];
		credentials: { id: number; name: string; kind: string; allowed_hosts: string[] }[];
		webhooks: { id: number; name: string; path: string; sample: Record<string, unknown> | null }[];
		channels: { id: number; name: string; provider: string; enabled: boolean }[];
	};
	time_zone: string;
}

// The definition format, see documentation/API.md#workflows.

export interface Operand {
	value?: unknown;
	path?: string;
	expression?: string;
}

export interface GroupCondition {
	type: 'group';
	op: 'and' | 'or';
	negate: boolean;
	items: Condition[];
}

export interface CompareCondition {
	type: 'compare';
	left: string;
	op: string;
	right?: Operand;
	right2?: Operand;
}

export interface ExpressionCondition {
	type: 'expression';
	expression: string;
}

export type Condition = GroupCondition | CompareCondition | ExpressionCondition;

export interface Trigger {
	id: string;
	type: string;
	config: Record<string, unknown>;
}

export interface Step {
	id: string;
	type: string;
	name: string;
	enabled: boolean;
	config: Record<string, unknown>;
	condition: Condition | null;
	on_error: 'stop' | 'continue' | 'else';
	error_steps?: Step[];
	then?: Step[];
	else?: Step[];
	steps?: Step[];
}

export interface Options {
	react_to_workflows: boolean;
	cooldown_seconds: number;
	max_duration_seconds: number;
	notify_on_failure: boolean;
	include_bulk: boolean;
}

export interface Definition {
	format: number;
	triggers: Trigger[];
	conditions: Condition | null;
	actions: Step[];
	else_actions: Step[];
	options: Options;
}

export interface Issue {
	path: string;
	message: string;
	code: string;
	severity: 'error' | 'warning';
	step_id: string | null;
}

export type RunStatus =
	'pending' | 'scheduled' | 'running' | 'success' | 'partial' | 'skipped' | 'failed' | 'cancelled';

export interface Workflow {
	id: number;
	name: string;
	description: string | null;
	icon: string | null;
	color: string | null;
	enabled: boolean;
	enabled_since: string | null;
	definition: Definition;
	format_version: number;
	revision: number;
	trigger_types: string[];
	issues: Issue[];
	created: string;
	updated: string;
	created_by: string | null;
	updated_by: string | null;
	last_run: string | null;
	last_status: RunStatus | null;
	run_count: number;
}

export interface WorkflowInput {
	name: string;
	description: string | null;
	icon: string | null;
	color: string | null;
	enabled: boolean;
	definition: Definition;
}

export interface LogEntry {
	id: string | null;
	type: string | null;
	name: string | null;
	status: string;
	message: string;
	depth: number;
	at?: string;
	detail?: Record<string, unknown>;
}

export interface Execution {
	id: number;
	workflow_id: number | null;
	workflow_name: string;
	workflow_revision: number;
	trigger_type: string;
	source: string | null;
	entity_type: string | null;
	entity_id: number | null;
	status: RunStatus;
	created: string;
	started: string | null;
	finished: string | null;
	duration_ms: number | null;
	resume_at: string | null;
	attempts: number;
	summary: string | null;
	error: string | null;
}

export interface ExecutionDetail extends Execution {
	steps: LogEntry[];
	event: Record<string, unknown> | null;
}

export interface SimulationResult {
	status: RunStatus | 'invalid';
	message?: string | null;
	log: LogEntry[];
	changes: { entity: string; id: number; field: string; old: unknown; new: unknown }[];
	issues: Issue[];
	variables?: Record<string, unknown>;
	resume_at?: string | null;
}

export interface Credential {
	id: number;
	name: string;
	kind: 'basic' | 'bearer' | 'api_key' | 'headers';
	config: Record<string, unknown>;
	allowed_hosts: string[];
	secrets_set: string[];
	used_by: number[];
	created: string;
	updated: string;
}

export interface CredentialInput {
	name: string;
	kind?: Credential['kind'];
	config: Record<string, unknown>;
	secrets: Record<string, unknown>;
	allowed_hosts: string[];
}

export interface Webhook {
	id: number;
	slug: string;
	name: string;
	enabled: boolean;
	rate_limit: number;
	path: string;
	sample: Record<string, unknown> | null;
	created: string;
	last_call: string | null;
	last_status: string | null;
	call_count: number;
	used_by: number[];
	token: string | null;
}

export interface TemplateParameter {
	key: string;
	kind: 'field' | 'integer' | 'number';
	label: string;
	required?: boolean;
	default?: unknown;
	entity?: string;
	types?: string[];
}

export interface Template {
	id: string;
	builtin: boolean;
	category: string | null;
	icon: string | null;
	color: string | null;
	name: string;
	description: string | null;
	parameters: TemplateParameter[];
	definition: Definition;
}

export interface Checked {
	definition: Definition;
	issues: Issue[];
	valid: boolean;
}

/** The server's reason for refusing, with the issues it found, if it sent them. */
export function refusal(e: unknown): { message: string; issues: Issue[]; current?: Workflow } {
	if (e instanceof HttpError) {
		const body = (e.body ?? {}) as { message?: string; issues?: Issue[]; current?: Workflow };
		return { message: body.message ?? e.message, issues: body.issues ?? [], current: body.current };
	}
	return { message: e instanceof Error ? e.message : String(e), issues: [] };
}

export const list = (signal?: AbortSignal) =>
	getJson<Workflow[]>('/workflow', { lang: catalogLang() }, signal);
export const get = (id: number, signal?: AbortSignal) =>
	getJson<Workflow>(`/workflow/${id}`, { lang: catalogLang() }, signal);
export const catalog = (signal?: AbortSignal) =>
	getJson<Catalog>('/workflow/catalog', { lang: catalogLang() }, signal);
export const create = (input: WorkflowInput) => postJson<Workflow>(lang('/workflow'), input);
export const update = (id: number, revision: number, input: Partial<WorkflowInput>) =>
	putJson<Workflow>(lang(`/workflow/${id}`), { ...input, revision });
export const setEnabled = (id: number, enabled: boolean) =>
	postJson<Workflow>(lang(`/workflow/${id}/enabled`), { enabled });
export const duplicate = (id: number) => postJson<Workflow>(lang(`/workflow/${id}/duplicate`), {});
export const remove = (id: number) => deleteResource(`/workflow/${id}`);
export const validate = (definition: Definition, workflowId?: number | null) =>
	postJson<Checked>(lang('/workflow/validate'), { definition, workflow_id: workflowId ?? null });
export const simulate = (
	definition: Definition,
	inputs: Record<string, unknown>,
	workflowId?: number | null
) =>
	postJson<SimulationResult>(lang('/workflow/simulate'), {
		definition,
		inputs,
		workflow_id: workflowId ?? null
	});
export const httpTest = (config: Record<string, unknown>, inputs: Record<string, unknown>, send: boolean) =>
	postJson<{
		ok: boolean;
		error?: string;
		request?: {
			method: string;
			url: string;
			query: [string, string][];
			headers: Record<string, string>;
			body: string | null;
		};
		response?: {
			status: number;
			headers: Record<string, string>;
			body: unknown;
			duration_ms: number;
			truncated: boolean;
		};
		missing?: string[];
	}>(lang('/workflow/http-test'), { config, inputs, send });
export const schedulePreview = (config: Record<string, unknown>) =>
	postJson<{ time_zone: string; next: string[] }>(lang('/workflow/schedule-preview'), config);
export const run = (id: number, entityType: string | null, entityIds: number[]) =>
	postJson<Execution[]>(
		lang(`/workflow/${id}/run`),
		entityType ? { entity_type: entityType, entity_ids: entityIds } : {}
	);
export const manual = (entityType: string, signal?: AbortSignal) =>
	getJson<{ id: number; name: string; icon: string | null; color: string | null; entity: string }[]>(
		'/workflow/manual',
		{ entity_type: entityType },
		signal
	);

export interface ExecutionFilter {
	workflow_id?: number;
	status?: string;
	entity_type?: string;
	entity_id?: number;
}

export async function executions(
	filter: ExecutionFilter,
	limit: number,
	offset: number,
	signal?: AbortSignal
): Promise<{ items: Execution[]; total: number }> {
	const page = await getList('/workflow/executions', { ...filter, limit, offset }, signal);
	return { items: page.items as Execution[], total: page.total };
}
export const execution = (id: number, signal?: AbortSignal) =>
	getJson<ExecutionDetail>(`/workflow/executions/${id}`, {}, signal);
export const cancelExecution = (id: number) =>
	postJson<Execution>(lang(`/workflow/executions/${id}/cancel`), {});
export const deleteExecution = (id: number) => deleteResource(`/workflow/executions/${id}`);

export const templates = (signal?: AbortSignal) =>
	getJson<Template[]>('/workflow/templates', { lang: catalogLang() }, signal);
export const useTemplate = (id: string, params: Record<string, unknown>) =>
	postJson<Checked>(lang(`/workflow/templates/${encodeURIComponent(id)}/use`), {
		params,
		lang: catalogLang()
	});
export const saveTemplate = (t: { name: string; description: string | null; definition: Definition }) =>
	postJson<Template>(lang('/workflow/templates'), t);
export const deleteTemplate = (id: string) => deleteResource(`/workflow/templates/${encodeURIComponent(id)}`);

export const exportWorkflows = (ids?: number[]) =>
	getJson<Record<string, unknown>>('/workflow/export', ids?.length ? { ids: ids.join(',') } : {});
export const importWorkflows = (document: Record<string, unknown>) =>
	postJson<Workflow[]>(lang('/workflow/import'), { document });

export const credentials = (signal?: AbortSignal) =>
	getJson<Credential[]>('/workflow/credentials', {}, signal);
export const createCredential = (c: CredentialInput) =>
	postJson<Credential>(lang('/workflow/credentials'), c);
export const updateCredential = (id: number, c: Partial<CredentialInput>) =>
	patchJson<Credential>(lang(`/workflow/credentials/${id}`), c);
export const deleteCredential = (id: number) => deleteResource(`/workflow/credentials/${id}`);

export const webhooks = (signal?: AbortSignal) => getJson<Webhook[]>('/workflow/webhooks', {}, signal);
export const createWebhook = (w: { name: string; enabled: boolean; rate_limit: number }) =>
	postJson<Webhook>(lang('/workflow/webhooks'), w);
export const updateWebhook = (
	id: number,
	w: Partial<{ name: string; enabled: boolean; rate_limit: number }>
) => patchJson<Webhook>(lang(`/workflow/webhooks/${id}`), w);
export const rotateWebhook = (id: number) => postJson<Webhook>(lang(`/workflow/webhooks/${id}/rotate`), {});
export const deleteWebhook = (id: number) => deleteResource(`/workflow/webhooks/${id}`);
