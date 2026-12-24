// What every part of the workflow editor needs: the catalog, the definition being edited and
// the problems the server found in it. Set once by the editor, read by the nested components.

import { getContext, setContext } from 'svelte';
import type { Catalog, Definition, Issue } from '$lib/api/workflows';
import { variablesAt, type Variable } from './model';
import * as m from '$lib/paraglide/messages';

const KEY = Symbol('workflow-editor');

export interface EditorContext {
	readonly catalog: Catalog;
	readonly definition: Definition;
	readonly issues: Issue[];
	/** Editing is for administrators; everyone else sees the editor read-only. */
	readonly readonly: boolean;
	readonly workflowId: number | null;
}

export function setEditor(ctx: EditorContext): void {
	setContext(KEY, ctx);
}

export function editor(): EditorContext {
	return getContext<EditorContext>(KEY);
}

export function variables(ctx: EditorContext, stepId: string | null): Variable[] {
	return variablesAt(ctx.catalog, ctx.definition, stepId, {
		general: m['workflows.vars.general'](),
		record: m['workflows.vars.record'](),
		event: m['workflows.vars.event'](),
		webhook: m['workflows.vars.webhook'](),
		steps: m['workflows.vars.steps'](),
		variables: m['workflows.vars.variables'](),
		loop: m['workflows.vars.loop']()
	});
}

/** The issues of one step or trigger, and of the definition's top level for null. */
export function issuesOf(ctx: EditorContext, id: string | null, pathPrefix?: string) {
	return ctx.issues.filter((i) =>
		id === null ? !i.step_id && (!pathPrefix || i.path.startsWith(pathPrefix)) : i.step_id === id
	);
}
