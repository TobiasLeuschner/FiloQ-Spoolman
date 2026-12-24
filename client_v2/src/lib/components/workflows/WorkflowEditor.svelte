<script lang="ts">
	// The editor of one workflow: When (triggers), Only if (conditions), Then and Otherwise
	// (steps), options, and a test run. The server checks the definition as it is edited and
	// is the authority on saving; this editor shows what it finds next to the parts concerned.
	import ArrowLeft from '@lucide/svelte/icons/arrow-left';
	import Save from '@lucide/svelte/icons/save';
	import FileStack from '@lucide/svelte/icons/file-stack';
	import Button from '../Button.svelte';
	import Card from '../Card.svelte';
	import Toggle from '../Toggle.svelte';
	import ConfirmDialog from '../ConfirmDialog.svelte';
	import TriggerList from './TriggerList.svelte';
	import StepList from './StepList.svelte';
	import ConditionEditor from './ConditionEditor.svelte';
	import SimulatePanel from './SimulatePanel.svelte';
	import RunLog from './RunLog.svelte';
	import './workflows.css';
	import type { Catalog, Definition, Issue, Workflow, WorkflowInput } from '$lib/api/workflows';
	import * as api from '$lib/api/workflows';
	import { setEditor } from '$lib/workflows/context';
	import { countSteps, emptyDefinition, emptyGroup } from '$lib/workflows/model';
	import { statusLabel } from '$lib/workflows/status';
	import { auth } from '$lib/stores/auth.svelte';
	import { toasts } from '$lib/stores/toasts.svelte';
	import { formatDateTime } from '$lib/utils/datetime';
	import { beforeNavigate, goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import * as m from '$lib/paraglide/messages';

	interface Draft {
		name: string;
		description: string | null;
		icon: string | null;
		color: string | null;
		definition: Definition;
	}

	let { workflowId, draft = null }: { workflowId: number | null; draft?: Draft | null } = $props();

	let admin = $derived(!auth.enabled || auth.isAdmin);
	let catalog = $state<Catalog | null>(null);
	let saved = $state<Workflow | null>(null);
	let name = $state('');
	let description = $state('');
	let color = $state('');
	let enabled = $state(false);
	let definition = $state<Definition>(emptyDefinition());
	let issues = $state<Issue[]>([]);
	let loadError = $state<string | null>(null);
	let saving = $state(false);
	let dirty = $state(false);
	let conflict = $state<Workflow | null>(null);
	let tab = $state<'edit' | 'test' | 'history'>('edit');

	setEditor({
		get catalog() {
			return catalog!;
		},
		get definition() {
			return definition;
		},
		get issues() {
			return issues;
		},
		get readonly() {
			return !admin;
		},
		get workflowId() {
			return workflowId;
		}
	});

	function adopt(w: Workflow) {
		saved = w;
		name = w.name;
		description = w.description ?? '';
		color = w.color ?? '';
		enabled = w.enabled;
		definition = w.definition;
		issues = w.issues;
		dirty = false;
	}

	$effect(() => {
		const ac = new AbortController();
		(async () => {
			try {
				const [cat, wf] = await Promise.all([
					api.catalog(ac.signal),
					workflowId !== null ? api.get(workflowId, ac.signal) : Promise.resolve(null)
				]);
				catalog = cat;
				if (wf) adopt(wf);
				else if (draft) {
					name = draft.name;
					description = draft.description ?? '';
					color = draft.color ?? '';
					definition = draft.definition;
					dirty = true;
				}
			} catch (e) {
				if (!ac.signal.aborted) loadError = api.refusal(e).message;
			}
		})();
		return () => ac.abort();
	});

	// The server's check, again after the edits settle.
	$effect(() => {
		if (!catalog) return;
		const snapshot = $state.snapshot(definition) as Definition;
		const timer = setTimeout(async () => {
			try {
				issues = (await api.validate(snapshot, workflowId)).issues;
			} catch {
				// The check is a help; saving reports what is wrong anyway.
			}
		}, 600);
		return () => clearTimeout(timer);
	});

	function change(patch: Partial<Definition>) {
		definition = { ...definition, ...patch };
		dirty = true;
	}

	let errors = $derived(issues.filter((i) => i.severity === 'error'));
	let general = $derived(issues.filter((i) => !i.step_id && !i.path.startsWith('triggers')));
	let canEnable = $derived(errors.length === 0 && definition.triggers.length > 0);

	function input(): WorkflowInput {
		return {
			name: name.trim(),
			description: description.trim() || null,
			icon: saved?.icon ?? draft?.icon ?? null,
			color: color || null,
			enabled: enabled && canEnable,
			definition: $state.snapshot(definition) as Definition
		};
	}

	async function save(revision?: number) {
		if (!name.trim()) {
			toasts.error(m['workflows.editor.nameRequired']());
			return;
		}
		saving = true;
		try {
			if (saved) {
				adopt(await api.update(saved.id, revision ?? saved.revision, input()));
			} else {
				const created = await api.create(input());
				adopt(created);
				sessionStorage.removeItem('workflow-draft');
				await goto(resolve(`/workflows/edit?id=${created.id}`), { replaceState: true });
			}
			conflict = null;
			toasts.success(m['workflows.editor.saved']());
		} catch (e) {
			const r = api.refusal(e);
			if (e instanceof Error && 'status' in e && (e as { status: number }).status === 409 && r.current) {
				conflict = r.current;
			} else {
				if (r.issues.length) issues = r.issues;
				toasts.error(r.message);
			}
		} finally {
			saving = false;
		}
	}

	async function toggleEnabled(value: boolean) {
		if (!saved || dirty) {
			enabled = value;
			dirty = true;
			return;
		}
		try {
			adopt(await api.setEnabled(saved.id, value));
		} catch (e) {
			toasts.error(api.refusal(e).message);
		}
	}

	async function asTemplate() {
		try {
			await api.saveTemplate({
				name: name.trim() || m['workflows.untitled'](),
				description: description.trim() || null,
				definition: $state.snapshot(definition) as Definition
			});
			toasts.success(m['workflows.editor.templateSaved']());
		} catch (e) {
			toasts.error(api.refusal(e).message);
		}
	}

	// Recent runs of this workflow, for the history tab.
	let runs = $state<api.Execution[]>([]);
	let openRun = $state<api.ExecutionDetail | null>(null);
	$effect(() => {
		if (tab !== 'history' || !saved) return;
		const ac = new AbortController();
		api
			.executions({ workflow_id: saved.id }, 30, 0, ac.signal)
			.then((p) => (runs = p.items))
			.catch(() => {});
		return () => ac.abort();
	});

	beforeNavigate((nav) => {
		if (dirty && admin && nav.type !== 'leave' && !confirm(m['workflows.editor.leave']())) nav.cancel();
	});
	$effect(() => {
		const warn = (e: BeforeUnloadEvent) => {
			if (dirty && admin) e.preventDefault();
		};
		window.addEventListener('beforeunload', warn);
		return () => window.removeEventListener('beforeunload', warn);
	});
</script>

<div class="editor">
	<div class="top">
		<Button variant="ghost" href={resolve('/workflows')}
			><ArrowLeft size={14} /> {m['workflows.title']()}</Button
		>
		{#if saved}
			<span class="wf-dim meta">
				{m['workflows.editor.revision']({ revision: saved.revision })}
				{#if saved.last_run}· {m['workflows.lastRun']()}
					{formatDateTime(saved.last_run)}
					<span class="wf-badge wf-status-{saved.last_status}">{statusLabel(saved.last_status)}</span>{/if}
			</span>
		{/if}
		<span class="spacer"></span>
		{#if catalog}
			<label class="wf-inline enable" title={canEnable ? '' : m['workflows.editor.cannotEnable']()}>
				<Toggle
					checked={enabled}
					disabled={!admin || (!enabled && !canEnable)}
					ariaLabel={m['workflows.enabled']()}
					onchange={toggleEnabled}
				/>
				{enabled ? m['workflows.enabled']() : m['workflows.disabled']()}
			</label>
			{#if admin}
				<Button variant="outline" onclick={asTemplate}
					><FileStack size={14} /> {m['workflows.editor.asTemplate']()}</Button
				>
				<Button variant="primary" onclick={() => save()} disabled={saving || (!dirty && !!saved)}>
					<Save size={14} />
					{saving ? m['workflows.editor.saving']() : m['workflows.editor.save']()}
				</Button>
			{/if}
		{/if}
	</div>

	{#if loadError}
		<p class="wf-error" role="alert">{loadError}</p>
	{:else if !catalog}
		<p class="wf-dim">{m['workflows.loading']()}</p>
	{:else}
		<div class="head-fields">
			<label class="wf-field grow">
				<span class="wf-label">{m['workflows.editor.name']()} *</span>
				<input
					class="wf-ctl name"
					disabled={!admin}
					bind:value={name}
					oninput={() => (dirty = true)}
					maxlength="128"
					placeholder={m['workflows.editor.namePlaceholder']()}
				/>
			</label>
			<label class="wf-field">
				<span class="wf-label">{m['workflows.editor.color']()}</span>
				<input
					class="wf-ctl color"
					type="color"
					disabled={!admin}
					value={color || '#4f8cff'}
					oninput={(e) => ((color = e.currentTarget.value), (dirty = true))}
				/>
			</label>
			<label class="wf-field wf-wide">
				<span class="wf-label">{m['workflows.editor.description']()}</span>
				<input
					class="wf-ctl"
					disabled={!admin}
					bind:value={description}
					oninput={() => (dirty = true)}
					maxlength="1024"
				/>
			</label>
		</div>

		{#if !admin}<p class="wf-help">{m['workflows.editor.readonly']()}</p>{/if}

		<div class="tabs" role="tablist" aria-label={m['workflows.editor.sections']()}>
			<button role="tab" class="tab" aria-selected={tab === 'edit'} onclick={() => (tab = 'edit')}
				>{m['workflows.editor.tabEdit']()}</button
			>
			<button role="tab" class="tab" aria-selected={tab === 'test'} onclick={() => (tab = 'test')}
				>{m['workflows.editor.tabTest']()}</button
			>
			{#if saved}
				<button role="tab" class="tab" aria-selected={tab === 'history'} onclick={() => (tab = 'history')}
					>{m['workflows.editor.tabHistory']()}</button
				>
			{/if}
		</div>

		{#if tab === 'edit'}
			{#if general.length}
				<div class="general" role="alert">
					{#each general as issue (issue.path + issue.code)}
						<p class={issue.severity === 'error' ? 'wf-error' : 'wf-warning'}>{issue.message}</p>
					{/each}
				</div>
			{/if}
			<section class="section">
				<h2>{m['workflows.editor.when']()}</h2>
				<p class="wf-help">{m['workflows.editor.whenHelp']()}</p>
				<TriggerList triggers={definition.triggers} onchange={(triggers) => change({ triggers })} />
			</section>

			<section class="section">
				<h2>{m['workflows.editor.onlyIf']()}</h2>
				{#if definition.conditions}
					<ConditionEditor
						condition={definition.conditions}
						stepId={null}
						onchange={(conditions) => change({ conditions })}
						onremove={() => change({ conditions: null })}
					/>
				{:else if admin}
					<button type="button" class="wf-link" onclick={() => change({ conditions: emptyGroup() })}
						>{m['workflows.editor.addConditions']()}</button
					>
				{:else}
					<p class="wf-dim">{m['workflows.editor.noConditions']()}</p>
				{/if}
			</section>

			<section class="section">
				<h2>{m['workflows.editor.then']()}</h2>
				<StepList steps={definition.actions} onchange={(actions) => change({ actions })} />
			</section>

			{#if definition.conditions || definition.else_actions.length}
				<section class="section">
					<h2>{m['workflows.editor.otherwise']()}</h2>
					<p class="wf-help">{m['workflows.editor.otherwiseHelp']()}</p>
					<StepList steps={definition.else_actions} onchange={(else_actions) => change({ else_actions })} />
				</section>
			{/if}

			<section class="section">
				<h2>{m['workflows.editor.options']()}</h2>
				<div class="wf-grid">
					<label class="wf-inline wf-wide">
						<input
							type="checkbox"
							disabled={!admin}
							checked={definition.options.react_to_workflows}
							onchange={(e) =>
								change({ options: { ...definition.options, react_to_workflows: e.currentTarget.checked } })}
						/>
						{m['workflows.opt.reactToWorkflows']()}
					</label>
					<label class="wf-inline wf-wide">
						<input
							type="checkbox"
							disabled={!admin}
							checked={definition.options.include_bulk}
							onchange={(e) =>
								change({ options: { ...definition.options, include_bulk: e.currentTarget.checked } })}
						/>
						{m['workflows.opt.includeBulk']()}
					</label>
					<label class="wf-inline wf-wide">
						<input
							type="checkbox"
							disabled={!admin}
							checked={definition.options.notify_on_failure}
							onchange={(e) =>
								change({ options: { ...definition.options, notify_on_failure: e.currentTarget.checked } })}
						/>
						{m['workflows.opt.notifyOnFailure']()}
					</label>
					<label class="wf-field">
						<span class="wf-label">{m['workflows.opt.cooldown']()}</span>
						<input
							class="wf-ctl"
							type="number"
							min="0"
							disabled={!admin}
							value={definition.options.cooldown_seconds}
							oninput={(e) =>
								change({
									options: {
										...definition.options,
										cooldown_seconds: Math.max(0, Number(e.currentTarget.value) || 0)
									}
								})}
						/>
					</label>
					<label class="wf-field">
						<span class="wf-label">{m['workflows.opt.maxDuration']()}</span>
						<input
							class="wf-ctl"
							type="number"
							min="1"
							disabled={!admin}
							value={definition.options.max_duration_seconds}
							oninput={(e) =>
								change({
									options: {
										...definition.options,
										max_duration_seconds: Math.max(1, Number(e.currentTarget.value) || 1)
									}
								})}
						/>
					</label>
				</div>
				<p class="wf-help">
					{m['workflows.editor.stepCount']({
						count: countSteps(definition.actions) + countSteps(definition.else_actions),
						max: catalog.limits.max_steps
					})}
				</p>
			</section>
		{:else if tab === 'test'}
			<Card>
				<div class="pad"><SimulatePanel {definition} /></div>
			</Card>
		{:else}
			<Card divided>
				{#each runs as r (r.id)}
					<button
						type="button"
						class="run"
						onclick={async () => (openRun = openRun?.id === r.id ? null : await api.execution(r.id))}
					>
						<span class="wf-badge wf-status-{r.status}">{statusLabel(r.status)}</span>
						<span>{formatDateTime(r.created)}</span>
						<span class="wf-dim">{r.entity_type ? `${r.entity_type} #${r.entity_id}` : ''}</span>
						<span class="wf-dim grow">{r.summary ?? r.error ?? ''}</span>
					</button>
					{#if openRun?.id === r.id}<div class="pad"><RunLog log={openRun.steps} /></div>{/if}
				{:else}
					<p class="pad wf-dim">{m['workflows.history.empty']()}</p>
				{/each}
			</Card>
		{/if}
	{/if}
</div>

<ConfirmDialog
	open={conflict !== null}
	title={m['workflows.editor.conflictTitle']()}
	lines={[
		m['workflows.editor.conflictText']({
			who: conflict?.updated_by ?? '—',
			when: conflict ? formatDateTime(conflict.updated) : ''
		})
	]}
	confirmLabel={m['workflows.editor.overwrite']()}
	busy={saving}
	onconfirm={() => save(conflict!.revision)}
	onclose={() => (conflict = null)}
/>

<style>
	.editor {
		display: flex;
		flex-direction: column;
		gap: 14px;
	}
	.top {
		display: flex;
		align-items: center;
		gap: 10px;
		flex-wrap: wrap;
	}
	.meta {
		font-size: 12px;
	}
	.spacer {
		flex: 1;
	}
	.enable {
		font-size: 12.5px;
	}
	.head-fields {
		display: grid;
		grid-template-columns: minmax(0, 1fr) auto;
		gap: 10px 14px;
	}
	.head-fields .wf-wide {
		grid-column: 1 / -1;
	}
	.name {
		font-size: 15px;
		font-weight: 600;
	}
	.color {
		width: 54px;
		padding: 2px;
		height: 32px;
	}
	.section {
		display: flex;
		flex-direction: column;
		gap: 8px;
		padding-bottom: 14px;
		border-bottom: 1px solid var(--border-soft);
	}
	h2 {
		margin: 0;
		font-size: 14px;
	}
	.general {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}
	.pad {
		padding: 14px;
	}
	.tabs {
		display: flex;
		gap: 4px;
		border-bottom: 1px solid var(--border);
		flex-wrap: wrap;
	}
	.tab {
		all: unset;
		cursor: pointer;
		padding: 9px 12px;
		font-size: 13px;
		color: var(--text-muted);
		border-bottom: 2px solid transparent;
		margin-bottom: -1px;
	}
	.tab[aria-selected='true'] {
		color: var(--text);
		border-bottom-color: var(--accent);
		font-weight: 600;
	}
	.tab:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: -2px;
	}
	.run {
		all: unset;
		box-sizing: border-box;
		cursor: pointer;
		display: flex;
		gap: 10px;
		align-items: baseline;
		padding: 9px 14px;
		width: 100%;
		font-size: 12.5px;
	}
	.run:hover {
		background: var(--accent-wash-soft);
	}
	.grow {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
</style>
