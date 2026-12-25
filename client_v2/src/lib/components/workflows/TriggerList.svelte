<script lang="ts">
	// The triggers of a workflow: any of them starts it. Schedules show when they fire next.
	import Trash from '@lucide/svelte/icons/trash-2';
	import Plus from '@lucide/svelte/icons/plus';
	import BlockIcon from './BlockIcon.svelte';
	import BlockPicker from './BlockPicker.svelte';
	import ConfigForm from './ConfigForm.svelte';
	import type { Trigger } from '$lib/api/workflows';
	import { schedulePreview } from '$lib/api/workflows';
	import { editor, issuesOf } from '$lib/workflows/context';
	import { cloneJson, findBlock, newTrigger } from '$lib/workflows/model';
	import { formatDateTime } from '$lib/utils/datetime';
	import * as m from '$lib/paraglide/messages';

	let { triggers, onchange }: { triggers: Trigger[]; onchange: (t: Trigger[]) => void } = $props();
	const ctx = editor();
	let picking = $state(false);
	let next = $state<Record<string, string[]>>({});

	// When the "at a time" schedules fire next, asked again after a change settles.
	$effect(() => {
		const schedules = triggers
			.filter((t) => t.type === 'schedule.time')
			.map((t) => ({ id: t.id, config: $state.snapshot(t.config) }));
		if (!schedules.length) return;
		const timer = setTimeout(async () => {
			for (const s of schedules) {
				try {
					next[s.id] = (await schedulePreview(s.config)).next;
				} catch {
					next[s.id] = [];
				}
			}
		}, 500);
		return () => clearTimeout(timer);
	});
</script>

<div class="triggers">
	{#each triggers as trigger, i (trigger.id)}
		{@const block = findBlock(ctx.catalog, trigger.type)}
		{@const issues = issuesOf(ctx, trigger.id)}
		<article class="trigger" aria-label={block?.label ?? trigger.type}>
			<header>
				<span class="icon"><BlockIcon name={block?.icon} /></span>
				<span class="label">{block?.label ?? trigger.type}</span>
				{#if i > 0}<span class="wf-badge">{m['workflows.or']()}</span>{/if}
				{#if !ctx.readonly}
					<button
						type="button"
						class="wf-icon-btn"
						aria-label={m['workflows.remove']()}
						onclick={() => onchange(triggers.filter((t) => t.id !== trigger.id))}><Trash size={14} /></button
					>
				{/if}
			</header>
			<div class="body">
				{#if block}
					{#if block.description}<p class="wf-help">{block.description}</p>{/if}
					{#if block.config.length}
						<ConfigForm
							{block}
							config={trigger.config}
							ownerId={trigger.id}
							isStep={false}
							onchange={(config) =>
								onchange(triggers.map((t) => (t.id === trigger.id ? { ...t, config } : t)))}
						/>
					{/if}
					{#if block.device}<p class="wf-help">{m['workflows.trigger.device']()}</p>{/if}
				{:else}
					<p class="wf-error">{m['workflows.unknownBlock']({ type: trigger.type })}</p>
				{/if}
				{#each issues as issue (issue.path + issue.code)}
					<p class={issue.severity === 'error' ? 'wf-error' : 'wf-warning'} role="alert">{issue.message}</p>
				{/each}
				{#if trigger.type === 'schedule.time' && next[trigger.id]?.length}
					<p class="wf-help">
						{m['workflows.trigger.next']()}
						{next[trigger.id]
							.slice(0, 3)
							.map((x) => formatDateTime(x))
							.join(' · ')}
					</p>
				{/if}
			</div>
		</article>
	{/each}
	{#if !ctx.readonly}
		<button type="button" class="add" onclick={() => (picking = true)}>
			<Plus size={14} />
			{triggers.length ? m['workflows.addTriggerOr']() : m['workflows.addTrigger']()}
		</button>
	{:else if !triggers.length}
		<p class="wf-dim">{m['workflows.noTriggers']()}</p>
	{/if}
</div>

{#if picking}
	<BlockPicker
		catalog={ctx.catalog}
		kind="trigger"
		onpick={(block, preset) => {
			const t = newTrigger(block);
			if (preset) t.config = { ...t.config, ...cloneJson(preset) };
			onchange([...triggers, t]);
			picking = false;
		}}
		onclose={() => (picking = false)}
	/>
{/if}

<style>
	.triggers {
		display: flex;
		flex-direction: column;
		gap: 8px;
	}
	.trigger {
		border: 1px solid var(--border);
		border-radius: var(--radius-md);
	}
	header {
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 8px 10px;
	}
	.icon {
		color: var(--accent-soft);
		display: inline-flex;
	}
	.label {
		flex: 1;
		font-weight: 600;
		font-size: 13px;
	}
	.body {
		padding: 0 14px 12px 36px;
		display: flex;
		flex-direction: column;
		gap: 8px;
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
	}
</style>
