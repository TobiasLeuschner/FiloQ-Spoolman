// What the workflow editor knows about the definition format, independent of how it is drawn.
// The server is the authority: it normalises and validates every definition. This module only
// builds sensible new pieces and works out what to offer where (fields, variables).

import type {
	Block,
	Catalog,
	Condition,
	ConfigField,
	Definition,
	FieldInfo,
	Step,
	Trigger
} from '$lib/api/workflows';

export const CONTAINERS = new Set(['logic.if', 'logic.for_each', 'logic.repeat']);

export function newId(prefix = 's'): string {
	const bytes = new Uint8Array(4);
	crypto.getRandomValues(bytes);
	return prefix + Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

export function emptyDefinition(): Definition {
	return {
		format: 1,
		triggers: [],
		conditions: null,
		actions: [],
		else_actions: [],
		options: {
			react_to_workflows: false,
			cooldown_seconds: 0,
			max_duration_seconds: 300,
			notify_on_failure: false,
			include_bulk: true
		}
	};
}

/**
 * A deep copy of a JSON value. Not structuredClone: the catalog and the definition being
 * edited live in Svelte state, whose proxies structuredClone refuses to copy.
 */
export function cloneJson<T>(value: T): T {
	return value === undefined ? value : (JSON.parse(JSON.stringify(value)) as T);
}

function defaults(block: Block): Record<string, unknown> {
	const config: Record<string, unknown> = {};
	for (const f of block.config) {
		if (f.default !== null && f.default !== undefined) config[f.key] = cloneJson(f.default);
	}
	return config;
}

export function newTrigger(block: Block): Trigger {
	return { id: newId('t'), type: block.type, config: defaults(block) };
}

export function newStep(block: Block, preset?: Record<string, unknown>): Step {
	const step: Step = {
		id: newId(),
		type: block.type,
		name: '',
		enabled: true,
		config: { ...defaults(block), ...cloneJson(preset ?? {}) },
		condition: null,
		on_error: 'stop'
	};
	if (block.type === 'logic.if') {
		step.then = [];
		step.else = [];
	} else if (CONTAINERS.has(block.type)) step.steps = [];
	return step;
}

/** A copy with new ids throughout, so the copy's results do not collide with the original's. */
export function copyStep(step: Step): Step {
	const copy = cloneJson(step);
	const renew = (s: Step) => {
		s.id = newId();
		for (const key of ['then', 'else', 'steps', 'error_steps'] as const) s[key]?.forEach(renew);
	};
	renew(copy);
	return copy;
}

export function emptyGroup(op: 'and' | 'or' = 'and'): Condition {
	return { type: 'group', op, negate: false, items: [] };
}

/** Whether a setting is shown, by its show_if rule against the other settings. */
export function visible(field: ConfigField, config: Record<string, unknown>, all: ConfigField[]): boolean {
	if (!field.show_if) return true;
	return Object.entries(field.show_if).every(([key, allowed]) => {
		const other = all.find((f) => f.key === key);
		const value = config[key] ?? other?.default;
		return allowed.includes(value as never);
	});
}

export function findBlock(catalog: Catalog, type: string): Block | undefined {
	return catalog.triggers.find((b) => b.type === type) ?? catalog.actions.find((b) => b.type === type);
}

// The entity a workflow runs on, which decides the spool/filament/vendor variables.

export function entityOf(catalog: Catalog, definition: Definition): string | null {
	for (const t of definition.triggers) {
		if (t.type === 'manual') {
			const e = t.config.entity;
			if (typeof e === 'string' && e !== 'none') return e;
			continue;
		}
		if (t.type === 'schedule.time') {
			const e = t.config.for_each;
			if (e === 'spool' || e === 'filament') return e;
			continue;
		}
		if (t.type === 'schedule.date_field') return (t.config.entity as string) || 'spool';
		const block = catalog.triggers.find((b) => b.type === t.type);
		if (block?.entity) return block.entity;
		if (t.type === 'webhook.received' && t.config.spool_id) return 'spool';
	}
	return null;
}

/** Fields of an entity matching a `field` setting's filter. */
export function fieldsFor(
	catalog: Catalog,
	filter: Record<string, unknown> | null,
	config: Record<string, unknown>,
	fallbackEntity: string | null
): { entity: string; fields: FieldInfo[] } {
	let entity = (filter?.entity as string) ?? fallbackEntity ?? 'spool';
	if (typeof filter?.entity_from === 'string') entity = (config[filter.entity_from] as string) || entity;
	let fields = catalog.fields[entity] ?? [];
	if (filter?.writable) fields = fields.filter((f) => f.writable);
	if (Array.isArray(filter?.types)) {
		const types = filter.types as string[];
		fields = fields.filter((f) => types.includes(f.type));
	}
	if (filter && filter.computed === false) fields = fields.filter((f) => !f.computed);
	return { entity, fields };
}

// Variables: what a step at a place in the definition can use.

export interface Variable {
	path: string;
	label: string;
	type: string;
	group: string;
}

/** Where in the definition a step is: the branch and the steps before it, outermost first. */
export interface Place {
	/** Steps that run before this one, in order, including those of enclosing steps. */
	before: Step[];
	/** Enclosing for-each steps, innermost last. */
	loops: Step[];
}

export function placeOf(definition: Definition, stepId: string | null): Place {
	const result: Place = { before: [], loops: [] };
	const walk = (steps: Step[], before: Step[], loops: Step[]): boolean => {
		const seen = [...before];
		for (const s of steps) {
			if (s.id === stepId) {
				result.before = seen;
				result.loops = loops;
				return true;
			}
			const inner = s.type === 'logic.for_each' ? [...loops, s] : loops;
			for (const key of ['then', 'else', 'steps', 'error_steps'] as const) {
				if (s[key] && walk(s[key]!, seen, inner)) return true;
			}
			seen.push(s);
		}
		return false;
	};
	if (stepId === null) return result;
	if (!walk(definition.actions, [], [])) walk(definition.else_actions, [], []);
	return result;
}

function flatten(value: unknown, prefix: string, out: Variable[], group: string, depth = 0) {
	if (depth > 4 || out.length > 300) return;
	if (value && typeof value === 'object' && !Array.isArray(value)) {
		for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
			const path = /^[A-Za-z_][A-Za-z0-9_]*$/.test(k) ? `${prefix}.${k}` : `${prefix}[${JSON.stringify(k)}]`;
			if (v && typeof v === 'object' && !Array.isArray(v)) flatten(v, path, out, group, depth + 1);
			else out.push({ path, label: k, type: Array.isArray(v) ? 'list' : typeof v, group });
		}
	}
}

export interface VariableGroups {
	general: string;
	record: string;
	event: string;
	webhook: string;
	steps: string;
	variables: string;
	loop: string;
}

export function variablesAt(
	catalog: Catalog,
	definition: Definition,
	stepId: string | null,
	labels: VariableGroups
): Variable[] {
	const out: Variable[] = [];
	for (const v of catalog.variables) out.push({ ...v, group: labels.general });
	const entity = entityOf(catalog, definition);
	const addFields = (e: string, prefix: string) => {
		for (const f of catalog.fields[e] ?? [])
			out.push({ path: `${prefix}.${f.path}`, label: f.label, type: f.type, group: labels.record });
	};
	if (entity === 'spool') {
		addFields('spool', 'spool');
		addFields('filament', 'filament');
		addFields('vendor', 'vendor');
	} else if (entity === 'filament') {
		addFields('filament', 'filament');
		addFields('vendor', 'vendor');
	} else if (entity === 'vendor') addFields('vendor', 'vendor');

	const types = new Set(definition.triggers.map((t) => t.type));
	const ev = (path: string, label: string, type = 'any') =>
		out.push({ path: `event.${path}`, label, type, group: labels.event });
	ev('type', 'type', 'text');
	ev('timestamp', 'timestamp', 'datetime');
	ev('source', 'source', 'text');
	if (
		[...types].some(
			(t) => t.includes('updated') || t.includes('changed') || t.includes('threshold') || t.includes('weight')
		)
	) {
		ev('field', 'field', 'text');
		ev('old_value', 'old_value');
		ev('new_value', 'new_value');
	}
	if ([...types].some((t) => t.startsWith('spool.tag_') || t.startsWith('tag.'))) {
		ev('uid', 'uid', 'text');
		if (types.has('tag.scanned') || types.has('tag.unknown')) {
			ev('reader', 'reader', 'text');
			ev('reader_name', 'reader_name', 'text');
		}
		if (types.has('spool.tag_added') || types.has('spool.tag_moved')) {
			ev('first_tag', 'first_tag', 'boolean');
			ev('moved_from_spool_id', 'moved_from_spool_id', 'integer');
		}
	}
	if (types.has('schedule.date_field') || types.has('schedule.time'))
		ev('scheduled_for', 'scheduled_for', 'datetime');
	if (types.has('workflow.called')) ev('caller', 'caller', 'text');
	if (entity) {
		for (const f of catalog.fields[entity] ?? []) {
			out.push({
				path: `event.before.${entity}.${f.path}`,
				label: `${f.label} (before)`,
				type: f.type,
				group: labels.event
			});
		}
	}

	const hook = definition.triggers.find((t) => t.type === 'webhook.received');
	if (hook) {
		out.push({ path: 'webhook.body', label: 'body', type: 'object', group: labels.webhook });
		out.push({ path: 'webhook.query', label: 'query', type: 'object', group: labels.webhook });
		out.push({ path: 'webhook.headers', label: 'headers', type: 'object', group: labels.webhook });
		const sample = catalog.references.webhooks.find((w) => w.id === hook.config.webhook_id)?.sample;
		if (sample?.body) flatten(sample.body, 'webhook.body', out, labels.webhook);
	}

	const place = placeOf(definition, stepId);
	for (const s of place.before) {
		const block = catalog.actions.find((b) => b.type === s.type);
		for (const o of block?.outputs ?? []) {
			out.push({
				path: `steps.${s.id}.${o.key}`,
				label: `${s.name || block!.label}: ${o.label}`,
				type: o.type,
				group: labels.steps
			});
		}
		if (s.type === 'http.request') {
			const sample = (s.config.sample_response as { body?: unknown } | undefined)?.body;
			let parsed = sample;
			if (typeof sample === 'string') {
				try {
					parsed = JSON.parse(sample);
				} catch {
					parsed = undefined;
				}
			}
			flatten(parsed, `steps.${s.id}.body`, out, labels.steps);
		}
		if (s.type === 'logic.set_variable' && typeof s.config.name === 'string' && s.config.name) {
			out.push({
				path: `variables.${s.config.name}`,
				label: s.config.name,
				type: (s.config.type as string) || 'any',
				group: labels.variables
			});
		}
	}
	if (place.loops.length) {
		out.push({ path: 'item', label: 'item', type: 'any', group: labels.loop });
		out.push({ path: 'index', label: 'index', type: 'integer', group: labels.loop });
	}
	return out;
}

export function countSteps(steps: Step[]): number {
	let n = 0;
	for (const s of steps) {
		n += 1;
		for (const key of ['then', 'else', 'steps', 'error_steps'] as const) n += countSteps(s[key] ?? []);
	}
	return n;
}
