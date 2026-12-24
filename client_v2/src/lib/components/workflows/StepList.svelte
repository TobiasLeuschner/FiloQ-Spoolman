<script lang="ts">
	// A list of steps as cards, each with its settings, its own condition, what happens when it
	// fails, and the steps nested in it. Recursive: nested lists use this component again.
	import ArrowUp from '@lucide/svelte/icons/arrow-up';
	import ArrowDown from '@lucide/svelte/icons/arrow-down';
	import Copy from '@lucide/svelte/icons/copy';
	import Trash from '@lucide/svelte/icons/trash-2';
	import ChevronDown from '@lucide/svelte/icons/chevron-down';
	import ChevronRight from '@lucide/svelte/icons/chevron-right';
	import Plus from '@lucide/svelte/icons/plus';
	import Toggle from '../Toggle.svelte';
	import BlockIcon from './BlockIcon.svelte';
	import BlockPicker from './BlockPicker.svelte';
	import ConfigForm from './ConfigForm.svelte';
	import HttpTest from './HttpTest.svelte';
	import ConditionEditor from './ConditionEditor.svelte';
	import Self from './StepList.svelte';
	import type { Step } from '$lib/api/workflows';
	import { editor, issuesOf } from '$lib/workflows/context';
	import { CONTAINERS, copyStep, emptyGroup, findBlock, newStep } from '$lib/workflows/model';
	import * as m from '$lib/paraglide/messages';

	interface Props {
		steps: Step[];
		depth?: number;
		addLabel?: string;
		onchange: (steps: Step[]) => void;
	}
	let { steps, depth = 0, addLabel, onchange }: Props = $props();
	const ctx = editor();
	let ro = $derived(ctx.readonly);
	let picking = $state(false);
	let collapsed = $state<Record<string, boolean>>({});

	let exclude = $derived([
		...(depth > 0 ? ['logic.delay'] : []),
		...(depth >= ctx.catalog.limits.max_depth - 1 ? [...CONTAINERS] : [])
	]);

	function replace(i: number, step: Step) {
		onchange(steps.map((s, j) => (j === i ? step : s)));
	}
	function patch(i: number, p: Partial<Step>) {
		replace(i, { ...steps[i], ...p });
	}
	function move(i: number, dir: -1 | 1) {
		const next = [...steps];
		[next[i], next[i + dir]] = [next[i + dir], next[i]];
		onchange(next);
	}
</script>

<div class="steps">
	{#each steps as step, i (step.id)}
		{@const block = findBlock(ctx.catalog, step.type)}
		{@const issues = issuesOf(ctx, step.id)}
		{@const errors = issues.filter((x) => x.severity === 'error')}
		{@const open = !collapsed[step.id]}
		<article
			class="step"
			class:off={!step.enabled}
			class:has-error={errors.length > 0}
			aria-label={step.name || block?.label || step.type}
		>
			<header>
				<button
					type="button"
					class="wf-icon-btn"
					aria-expanded={open}
					aria-label={open ? m['workflows.collapse']() : m['workflows.expand']()}
					onclick={() => (collapsed[step.id] = open)}
				>
					{#if open}<ChevronDown size={15} />{:else}<ChevronRight size={15} />{/if}
				</button>
				<span class="icon"><BlockIcon name={block?.icon} /></span>
				<div class="title">
					<span class="kind">{block?.label ?? step.type}</span>
					{#if ro}
						{#if step.name}<span class="name">{step.name}</span>{/if}
					{:else}
						<input
							class="name-input"
							aria-label={m['workflows.step.name']()}
							placeholder={m['workflows.step.namePlaceholder']()}
							value={step.name}
							oninput={(e) => patch(i, { name: e.currentTarget.value })}
						/>
					{/if}
				</div>
				{#if errors.length}<span class="wf-badge danger"
						>{m['workflows.issueCount']({ count: errors.length })}</span
					>{/if}
				{#if step.condition}<span class="wf-badge accent">{m['workflows.step.conditional']()}</span>{/if}
				{#if !ro}
					<div class="tools">
						<button
							type="button"
							class="wf-icon-btn"
							aria-label={m['workflows.moveUp']()}
							disabled={i === 0}
							onclick={() => move(i, -1)}><ArrowUp size={14} /></button
						>
						<button
							type="button"
							class="wf-icon-btn"
							aria-label={m['workflows.moveDown']()}
							disabled={i === steps.length - 1}
							onclick={() => move(i, 1)}><ArrowDown size={14} /></button
						>
						<button
							type="button"
							class="wf-icon-btn"
							aria-label={m['workflows.duplicate']()}
							onclick={() => onchange([...steps.slice(0, i + 1), copyStep(step), ...steps.slice(i + 1)])}
							><Copy size={14} /></button
						>
						<button
							type="button"
							class="wf-icon-btn"
							aria-label={m['workflows.remove']()}
							onclick={() => onchange(steps.filter((_, j) => j !== i))}><Trash size={14} /></button
						>
						<Toggle
							checked={step.enabled}
							ariaLabel={m['workflows.step.enabled']()}
							onchange={(v) => patch(i, { enabled: v })}
						/>
					</div>
				{/if}
			</header>
			{#if open}
				<div class="body">
					{#if !block}
						<p class="wf-error">{m['workflows.unknownBlock']({ type: step.type })}</p>
					{:else}
						{#if block.description}<p class="wf-help">{block.description}</p>{/if}
						<ConfigForm
							{block}
							config={step.config}
							ownerId={step.id}
							isStep
							onchange={(config) => patch(i, { config })}
						/>
						{#if step.type === 'http.request' && !ro}<HttpTest config={step.config} />{/if}
					{/if}
					{#each issues.filter((x) => !x.path.includes('.config.')) as issue (issue.path + issue.code)}
						<p class={issue.severity === 'error' ? 'wf-error' : 'wf-warning'} role="alert">{issue.message}</p>
					{/each}

					<div class="extras">
						<div class="extra">
							<span class="wf-label">{m['workflows.step.condition']()}</span>
							{#if step.condition}
								<ConditionEditor
									condition={step.condition}
									stepId={step.id}
									onchange={(c) => patch(i, { condition: c })}
									onremove={() => patch(i, { condition: null })}
								/>
							{:else if !ro}
								<button type="button" class="wf-link" onclick={() => patch(i, { condition: emptyGroup() })}
									>{m['workflows.step.addCondition']()}</button
								>
							{:else}
								<span class="wf-dim">{m['workflows.step.always']()}</span>
							{/if}
						</div>
						<label class="extra">
							<span class="wf-label">{m['workflows.step.onError']()}</span>
							<select
								class="wf-ctl"
								disabled={ro}
								value={step.on_error}
								onchange={(e) => {
									const on_error = e.currentTarget.value as Step['on_error'];
									patch(i, {
										on_error,
										error_steps: on_error === 'else' ? (step.error_steps ?? []) : undefined
									});
								}}
							>
								<option value="stop">{m['workflows.step.onErrorStop']()}</option>
								<option value="continue">{m['workflows.step.onErrorContinue']()}</option>
								<option value="else">{m['workflows.step.onErrorElse']()}</option>
							</select>
						</label>
					</div>

					{#if step.type === 'logic.if'}
						<div class="branch">
							<h4>{m['workflows.step.then']()}</h4>
							<Self steps={step.then ?? []} depth={depth + 1} onchange={(s) => patch(i, { then: s })} />
						</div>
						<div class="branch">
							<h4>{m['workflows.step.else']()}</h4>
							<Self steps={step.else ?? []} depth={depth + 1} onchange={(s) => patch(i, { else: s })} />
						</div>
					{:else if CONTAINERS.has(step.type)}
						<div class="branch">
							<h4>
								{step.type === 'logic.for_each'
									? m['workflows.step.forEachBody']()
									: m['workflows.step.repeatBody']()}
							</h4>
							<Self steps={step.steps ?? []} depth={depth + 1} onchange={(s) => patch(i, { steps: s })} />
						</div>
					{/if}
					{#if step.on_error === 'else'}
						<div class="branch error">
							<h4>{m['workflows.step.errorSteps']()}</h4>
							<Self
								steps={step.error_steps ?? []}
								depth={depth + 1}
								onchange={(s) => patch(i, { error_steps: s })}
							/>
						</div>
					{/if}
				</div>
			{/if}
		</article>
	{/each}
	{#if !ro}
		<button type="button" class="add" onclick={() => (picking = true)}>
			<Plus size={14} />
			{addLabel ?? m['workflows.addStep']()}
		</button>
	{:else if !steps.length}
		<p class="wf-dim">{m['workflows.noSteps']()}</p>
	{/if}
</div>

{#if picking}
	<BlockPicker
		catalog={ctx.catalog}
		kind="action"
		{exclude}
		onpick={(block, preset) => {
			onchange([...steps, newStep(block, preset)]);
			picking = false;
		}}
		onclose={() => (picking = false)}
	/>
{/if}

<style>
	.steps {
		display: flex;
		flex-direction: column;
		gap: 8px;
	}
	.step {
		border: 1px solid var(--border);
		border-radius: var(--radius-md);
		background: var(--surface);
	}
	.step.off {
		opacity: 0.6;
	}
	.step.has-error {
		border-color: var(--danger);
	}
	header {
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 6px 8px;
		flex-wrap: wrap;
	}
	.icon {
		color: var(--accent-soft);
		display: inline-flex;
	}
	.title {
		display: flex;
		align-items: baseline;
		gap: 8px;
		flex: 1;
		min-width: 160px;
	}
	.kind {
		font-weight: 600;
		font-size: 13px;
		white-space: nowrap;
	}
	.name {
		font-size: 12.5px;
		color: var(--text-muted);
	}
	.name-input {
		all: unset;
		flex: 1;
		min-width: 80px;
		font-size: 12.5px;
		color: var(--text-muted);
		border-bottom: 1px dashed transparent;
	}
	.name-input:hover,
	.name-input:focus {
		border-bottom-color: var(--border-strong);
	}
	.tools {
		display: flex;
		align-items: center;
		gap: 2px;
	}
	.body {
		padding: 4px 14px 14px 44px;
		display: flex;
		flex-direction: column;
		gap: 10px;
		border-top: 1px solid var(--border-soft);
	}
	.extras {
		display: grid;
		grid-template-columns: minmax(0, 2fr) minmax(180px, 1fr);
		gap: 10px 14px;
		align-items: start;
		padding-top: 8px;
		border-top: 1px dashed var(--border-soft);
	}
	.extra {
		display: flex;
		flex-direction: column;
		gap: 4px;
		min-width: 0;
	}
	.branch {
		border-left: 2px solid var(--accent-border);
		padding-left: 10px;
	}
	.branch.error {
		border-left-color: var(--danger);
	}
	h4 {
		margin: 0 0 6px;
		font-size: 11.5px;
		color: var(--text-dim);
	}
	.add {
		all: unset;
		cursor: pointer;
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: 6px;
		padding: 8px;
		border: 1px dashed var(--border-strong);
		border-radius: var(--radius-md);
		font-size: 12.5px;
		color: var(--accent-link);
	}
	.add:hover,
	.add:focus-visible {
		border-color: var(--accent);
	}
	@media (max-width: 720px) {
		.body {
			padding-left: 12px;
		}
		.extras {
			grid-template-columns: 1fr;
		}
	}
</style>
