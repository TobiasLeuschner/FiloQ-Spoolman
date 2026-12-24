<script lang="ts">
	// The settings of a trigger or step, drawn from the catalog's description of the block.
	// Each setting kind has its control; a kind this client does not know falls back to a text
	// field, so a newer server still works.
	import ChevronDown from '@lucide/svelte/icons/chevron-down';
	import ChevronRight from '@lucide/svelte/icons/chevron-right';
	import TemplateInput from './TemplateInput.svelte';
	import ValueEditor from './ValueEditor.svelte';
	import DurationInput from './DurationInput.svelte';
	import KvList from './KvList.svelte';
	import ConditionEditor from './ConditionEditor.svelte';
	import type { Block, ConfigField } from '$lib/api/workflows';
	import { editor, issuesOf } from '$lib/workflows/context';
	import { emptyGroup, fieldsFor, visible } from '$lib/workflows/model';
	import * as m from '$lib/paraglide/messages';

	interface Props {
		block: Block;
		config: Record<string, unknown>;
		/** The trigger's or step's id: for its variables and its issues. */
		ownerId: string;
		/** Whether this is a step (variables of earlier steps) or a trigger. */
		isStep: boolean;
		onchange: (config: Record<string, unknown>) => void;
	}
	let { block, config, ownerId, isStep, onchange }: Props = $props();
	const ctx = editor();
	let ro = $derived(ctx.readonly);
	let showAdvanced = $state(false);
	const uid = $props.id();

	let shown = $derived(block.config.filter((f) => visible(f, config, block.config)));
	let basic = $derived(shown.filter((f) => !f.advanced));
	let advanced = $derived(shown.filter((f) => f.advanced));
	let issues = $derived(issuesOf(ctx, ownerId));
	let varsOwner = $derived(isStep ? ownerId : null);

	const WEEKDAYS = $derived([
		m['workflows.weekday.mon'](),
		m['workflows.weekday.tue'](),
		m['workflows.weekday.wed'](),
		m['workflows.weekday.thu'](),
		m['workflows.weekday.fri'](),
		m['workflows.weekday.sat'](),
		m['workflows.weekday.sun']()
	]);

	function set(key: string, value: unknown) {
		const next = { ...config };
		if (value === undefined) delete next[key];
		else next[key] = value;
		onchange(next);
	}
	function value(f: ConfigField): unknown {
		return config[f.key] ?? f.default ?? null;
	}
	function issueFor(f: ConfigField): string | undefined {
		return issues.find((i) => i.path.endsWith(`.config.${f.key}`) || i.path.includes(`.config.${f.key}.`))
			?.message;
	}
	function jsonText(v: unknown): string {
		if (v == null) return '';
		return typeof v === 'string' ? v : JSON.stringify(v, null, 2);
	}
	function wideKind(kind: string): boolean {
		return [
			'template_multiline',
			'textarea',
			'condition',
			'kv_list',
			'json_template',
			'value',
			'http_response',
			'multiselect',
			'channels',
			'weekdays'
		].includes(kind);
	}
</script>

{#snippet control(f: ConfigField)}
	{@const v = value(f)}
	{@const id = `${uid}-${f.key}`}
	{@const problem = issueFor(f)}
	<div class="wf-field" class:wf-wide={wideKind(f.kind)}>
		{#if f.kind !== 'boolean'}
			<label class="wf-label" for={id}>{f.label}{f.required ? ' *' : ''}</label>
		{/if}
		{#if f.kind === 'boolean'}
			<label class="wf-inline">
				<input
					{id}
					type="checkbox"
					disabled={ro}
					checked={v === true}
					onchange={(e) => set(f.key, e.currentTarget.checked)}
				/>
				{f.label}
			</label>
		{:else if f.kind === 'select'}
			<select
				{id}
				class="wf-ctl"
				disabled={ro}
				value={String(v ?? '')}
				onchange={(e) => set(f.key, e.currentTarget.value)}
			>
				{#each f.options as o (o.value)}<option value={o.value}>{o.label}</option>{/each}
			</select>
		{:else if f.kind === 'multiselect'}
			{@const chosen = Array.isArray(v) ? (v as string[]) : []}
			<div class="checks" role="group" aria-labelledby={id}>
				{#each f.options as o (o.value)}
					<label class="wf-inline">
						<input
							type="checkbox"
							disabled={ro}
							checked={chosen.includes(o.value)}
							onchange={(e) =>
								set(
									f.key,
									e.currentTarget.checked ? [...chosen, o.value] : chosen.filter((x) => x !== o.value)
								)}
						/>
						{o.label}
					</label>
				{/each}
			</div>
		{:else if f.kind === 'field'}
			{@const avail = fieldsFor(ctx.catalog, f.filter, config, block.entity)}
			{@const current = String(v ?? '')}
			<select
				{id}
				class="wf-ctl"
				class:invalid={!!problem}
				disabled={ro}
				value={current}
				onchange={(e) => set(f.key, e.currentTarget.value)}
			>
				<option value="">{m['workflows.choose']()}</option>
				{#each avail.fields as fi (fi.path)}
					<option value={fi.path}>{fi.label}{fi.extra ? ` (${m['workflows.ownField']()})` : ''}</option>
				{/each}
				{#if current && !avail.fields.some((fi) => fi.path === current)}
					<option value={current}>{current} ({m['workflows.missingField']()})</option>
				{/if}
			</select>
		{:else if f.kind === 'value'}
			{@const fieldSetting = block.config.find((c) => c.kind === 'field')}
			{@const target = fieldsFor(ctx.catalog, fieldSetting?.filter ?? null, config, block.entity).fields.find(
				(fi) => fi.path === config[fieldSetting?.key ?? 'field']
			)}
			<ValueEditor
				value={v as never}
				field={target}
				stepId={ownerId}
				disabled={ro}
				onchange={(x) => set(f.key, x)}
			/>
		{:else if f.kind === 'duration'}
			<DurationInput
				value={v as never}
				label={f.label}
				disabled={ro}
				optional={!f.required}
				onchange={(x) => set(f.key, x ?? undefined)}
			/>
		{:else if f.kind === 'condition'}
			{#if v}
				<ConditionEditor
					condition={v as never}
					stepId={varsOwner}
					onchange={(c) => set(f.key, c)}
					onremove={() => set(f.key, undefined)}
				/>
			{:else if !ro}
				<button type="button" class="wf-link" onclick={() => set(f.key, emptyGroup())}
					>{m['workflows.cond.add']()}</button
				>
			{:else}
				<span class="wf-dim">—</span>
			{/if}
		{:else if f.kind === 'credential'}
			<select
				{id}
				class="wf-ctl"
				class:invalid={!!problem}
				disabled={ro}
				value={String(v ?? '')}
				onchange={(e) => set(f.key, e.currentTarget.value ? Number(e.currentTarget.value) : undefined)}
			>
				<option value="">{m['workflows.none']()}</option>
				{#each ctx.catalog.references.credentials as c (c.id)}
					<option value={String(c.id)}>{c.name} ({c.allowed_hosts.join(', ') || '—'})</option>
				{/each}
			</select>
		{:else if f.kind === 'webhook'}
			<select
				{id}
				class="wf-ctl"
				class:invalid={!!problem}
				disabled={ro}
				value={String(v ?? '')}
				onchange={(e) => set(f.key, e.currentTarget.value ? Number(e.currentTarget.value) : undefined)}
			>
				<option value="">{m['workflows.choose']()}</option>
				{#each ctx.catalog.references.webhooks as w (w.id)}<option value={String(w.id)}>{w.name}</option
					>{/each}
			</select>
			{#if !ctx.catalog.references.webhooks.length}<p class="wf-help">
					{m['workflows.webhooks.noneYet']()}
				</p>{/if}
		{:else if f.kind === 'workflow'}
			<select
				{id}
				class="wf-ctl"
				class:invalid={!!problem}
				disabled={ro}
				value={String(v ?? '')}
				onchange={(e) => set(f.key, e.currentTarget.value ? Number(e.currentTarget.value) : undefined)}
			>
				<option value="">{m['workflows.choose']()}</option>
				{#each ctx.catalog.references.workflows.filter((w) => w.id !== ctx.workflowId) as w (w.id)}
					<option value={String(w.id)}
						>{w.name}{w.callable ? '' : ` (${m['workflows.notCallable']()})`}</option
					>
				{/each}
			</select>
		{:else if f.kind === 'channels'}
			{@const chosen = Array.isArray(v) ? (v as number[]) : []}
			<div class="checks" role="group" aria-label={f.label}>
				{#each ctx.catalog.references.channels as c (c.id)}
					<label class="wf-inline">
						<input
							type="checkbox"
							disabled={ro}
							checked={chosen.includes(c.id)}
							onchange={(e) =>
								set(f.key, e.currentTarget.checked ? [...chosen, c.id] : chosen.filter((x) => x !== c.id))}
						/>
						{c.name}
					</label>
				{:else}
					<span class="wf-dim">{m['workflows.channels.none']()}</span>
				{/each}
			</div>
			<p class="wf-help">{m['workflows.channels.help']()}</p>
		{:else if f.kind === 'kv_list'}
			<KvList value={v as never} stepId={ownerId} disabled={ro} onchange={(x) => set(f.key, x)} />
		{:else if f.kind === 'json_template'}
			<TemplateInput
				value={jsonText(v)}
				multiline
				mono
				stepId={varsOwner}
				disabled={ro}
				invalid={!!problem}
				label={f.label}
				placeholder={'{"weight": "{{spool.remaining_weight}}"}'}
				onchange={(x) => set(f.key, x)}
			/>
		{:else if f.kind === 'http_response'}
			{@const sample = (v ?? {}) as { status?: number; body?: unknown }}
			<div class="wf-row">
				<input
					class="wf-ctl status"
					type="number"
					aria-label={m['workflows.http.status']()}
					placeholder="200"
					disabled={ro}
					value={sample.status ?? ''}
					oninput={(e) => set(f.key, { ...sample, status: Number(e.currentTarget.value) || 200 })}
				/>
			</div>
			<textarea
				class="wf-ctl mono"
				rows="3"
				aria-label={m['workflows.http.sampleBody']()}
				placeholder={'{"id": 7}'}
				disabled={ro}
				value={jsonText(sample.body)}
				oninput={(e) => set(f.key, { ...sample, status: sample.status ?? 200, body: e.currentTarget.value })}
			></textarea>
		{:else if f.kind === 'time'}
			<input
				{id}
				class="wf-ctl"
				type="time"
				disabled={ro}
				value={String(v ?? '')}
				onchange={(e) => set(f.key, e.currentTarget.value)}
			/>
		{:else if f.kind === 'date'}
			<input
				{id}
				class="wf-ctl"
				type="date"
				disabled={ro}
				value={String(v ?? '')}
				onchange={(e) => set(f.key, e.currentTarget.value)}
			/>
		{:else if f.kind === 'weekdays'}
			{@const chosen = Array.isArray(v) ? (v as number[]) : []}
			<div class="checks days" role="group" aria-label={f.label}>
				{#each WEEKDAYS as day, i (i)}
					<label class="wf-inline">
						<input
							type="checkbox"
							disabled={ro}
							checked={chosen.includes(i)}
							onchange={(e) =>
								set(f.key, e.currentTarget.checked ? [...chosen, i].sort() : chosen.filter((x) => x !== i))}
						/>
						{day}
					</label>
				{/each}
			</div>
		{:else if f.kind === 'number' || f.kind === 'integer'}
			<input
				{id}
				class="wf-ctl"
				class:invalid={!!problem}
				type="number"
				step={f.kind === 'integer' ? 1 : 'any'}
				disabled={ro}
				value={v ?? ''}
				oninput={(e) => set(f.key, e.currentTarget.value === '' ? undefined : Number(e.currentTarget.value))}
			/>
		{:else if f.kind === 'expression'}
			<TemplateInput
				value={v == null ? '' : String(v)}
				mode="expression"
				stepId={varsOwner}
				disabled={ro}
				invalid={!!problem}
				label={f.label}
				onchange={(x) => set(f.key, x)}
			/>
		{:else if f.kind === 'textarea'}
			<TemplateInput
				value={String(v ?? '')}
				mode="text"
				multiline
				stepId={varsOwner}
				disabled={ro}
				label={f.label}
				onchange={(x) => set(f.key, x)}
			/>
		{:else if f.kind === 'template_multiline'}
			<TemplateInput
				value={String(v ?? '')}
				multiline
				stepId={varsOwner}
				disabled={ro}
				invalid={!!problem}
				label={f.label}
				onchange={(x) => set(f.key, x)}
			/>
		{:else}
			<TemplateInput
				value={v == null ? '' : String(v)}
				mode={f.kind === 'template' ? 'template' : 'text'}
				mono={f.kind === 'variable_name'}
				stepId={varsOwner}
				disabled={ro}
				invalid={!!problem}
				label={f.label}
				onchange={(x) => set(f.key, x)}
			/>
		{/if}
		{#if f.help && f.kind !== 'channels'}<p class="wf-help">{f.help}</p>{/if}
		{#if problem}<p class="wf-error" role="alert">{problem}</p>{/if}
	</div>
{/snippet}

<div class="wf-grid">
	{#each basic as f (f.key)}{@render control(f)}{/each}
</div>
{#if advanced.length}
	<button
		type="button"
		class="wf-link more"
		aria-expanded={showAdvanced}
		onclick={() => (showAdvanced = !showAdvanced)}
	>
		{#if showAdvanced}<ChevronDown size={13} />{:else}<ChevronRight size={13} />{/if}
		{m['workflows.moreSettings']()}
	</button>
	{#if showAdvanced}
		<div class="wf-grid">
			{#each advanced as f (f.key)}{@render control(f)}{/each}
		</div>
	{/if}
{/if}

<style>
	.checks {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
	}
	.checks.days {
		grid-template-columns: repeat(auto-fill, minmax(70px, 1fr));
	}
	.status {
		width: 100px;
	}
	.more {
		display: inline-flex;
		align-items: center;
		gap: 4px;
		margin-top: 8px;
		font-size: 12px;
	}
</style>
