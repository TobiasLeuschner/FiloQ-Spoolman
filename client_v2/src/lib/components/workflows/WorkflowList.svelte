<script lang="ts">
	// All workflows: switch them on and off, run, duplicate, export, delete; start new ones
	// from scratch, from a template or from an exported file.
	import Plus from '@lucide/svelte/icons/plus';
	import FileStack from '@lucide/svelte/icons/file-stack';
	import Upload from '@lucide/svelte/icons/upload';
	import Download from '@lucide/svelte/icons/download';
	import Play from '@lucide/svelte/icons/play';
	import Copy from '@lucide/svelte/icons/copy';
	import Trash from '@lucide/svelte/icons/trash-2';
	import Button from '../Button.svelte';
	import Card from '../Card.svelte';
	import Toggle from '../Toggle.svelte';
	import ConfirmDialog from '../ConfirmDialog.svelte';
	import BlockIcon from './BlockIcon.svelte';
	import TemplateDialog from './TemplateDialog.svelte';
	import RunDialog from './RunDialog.svelte';
	import type { Catalog, Workflow } from '$lib/api/workflows';
	import * as api from '$lib/api/workflows';
	import { statusLabel } from '$lib/workflows/status';
	import { auth } from '$lib/stores/auth.svelte';
	import { toasts } from '$lib/stores/toasts.svelte';
	import { formatDateTime } from '$lib/utils/datetime';
	import { resolve } from '$app/paths';
	import * as m from '$lib/paraglide/messages';

	let admin = $derived(!auth.enabled || auth.isAdmin);
	let canRun = $derived(!auth.enabled || auth.canEdit);

	let workflows = $state<Workflow[] | null>(null);
	let catalog = $state<Catalog | null>(null);
	let error = $state<string | null>(null);
	let query = $state('');
	let templating = $state(false);
	let running = $state<Workflow | null>(null);
	let deleting = $state<Workflow | null>(null);
	let busy = $state(false);
	let fileInput = $state<HTMLInputElement | null>(null);

	async function load(signal?: AbortSignal) {
		try {
			const [list, cat] = await Promise.all([
				api.list(signal),
				catalog ? Promise.resolve(catalog) : api.catalog(signal)
			]);
			workflows = list;
			catalog = cat;
		} catch (e) {
			if (!signal?.aborted) error = api.refusal(e).message;
		}
	}
	$effect(() => {
		const ac = new AbortController();
		void load(ac.signal);
		return () => ac.abort();
	});

	let shown = $derived(
		(workflows ?? []).filter((w) => {
			const q = query.trim().toLowerCase();
			return !q || w.name.toLowerCase().includes(q) || (w.description ?? '').toLowerCase().includes(q);
		})
	);

	function triggerLabels(w: Workflow): string {
		return w.trigger_types.map((t) => catalog?.triggers.find((b) => b.type === t)?.label ?? t).join(' · ');
	}
	function firstIcon(w: Workflow): string | null {
		return w.icon ?? catalog?.triggers.find((b) => b.type === w.trigger_types[0])?.icon ?? 'workflow';
	}
	function manualEntity(w: Workflow): string | null {
		const e = w.definition.triggers.find((t) => t.type === 'manual')?.config.entity;
		return typeof e === 'string' && e !== 'none' ? e : null;
	}
	function replace(w: Workflow) {
		workflows = (workflows ?? []).map((x) => (x.id === w.id ? w : x));
	}

	async function toggle(w: Workflow, enabled: boolean) {
		try {
			replace(await api.setEnabled(w.id, enabled));
			toasts.success(enabled ? m['workflows.list.switchedOn']() : m['workflows.list.switchedOff']());
		} catch (e) {
			toasts.error(api.refusal(e).message);
		}
	}
	async function copy(w: Workflow) {
		try {
			const c = await api.duplicate(w.id);
			workflows = [...(workflows ?? []), c];
			toasts.success(m['workflows.list.duplicated']());
		} catch (e) {
			toasts.error(api.refusal(e).message);
		}
	}
	function download(name: string, data: unknown) {
		const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
		const url = URL.createObjectURL(blob);
		const a = document.createElement('a');
		a.href = url;
		a.download = name;
		a.click();
		setTimeout(() => URL.revokeObjectURL(url), 1000);
	}
	async function exportSome(ids?: number[]) {
		try {
			const doc = await api.exportWorkflows(ids);
			const stamp = new Date().toISOString().slice(0, 10);
			download(ids?.length === 1 ? `workflow-${ids[0]}-${stamp}.json` : `workflows-${stamp}.json`, doc);
		} catch (e) {
			toasts.error(api.refusal(e).message);
		}
	}
	async function importFile(file: File) {
		try {
			const doc = JSON.parse(await file.text());
			const created = await api.importWorkflows(doc);
			workflows = [...(workflows ?? []), ...created];
			toasts.success(m['workflows.list.imported']({ count: created.length }));
		} catch (e) {
			toasts.error(e instanceof SyntaxError ? m['workflows.list.badFile']() : api.refusal(e).message);
		}
	}
	async function confirmDelete() {
		if (!deleting) return;
		busy = true;
		try {
			await api.remove(deleting.id);
			workflows = (workflows ?? []).filter((w) => w.id !== deleting!.id);
			toasts.success(m['workflows.list.deleted']());
			deleting = null;
		} catch (e) {
			toasts.error(api.refusal(e).message);
		} finally {
			busy = false;
		}
	}
</script>

<div class="list">
	<div class="toolbar">
		<input
			class="wf-ctl search"
			type="search"
			placeholder={m['workflows.list.search']()}
			aria-label={m['workflows.list.search']()}
			bind:value={query}
		/>
		<span class="spacer"></span>
		{#if admin}
			<Button variant="outline" onclick={() => fileInput?.click()}
				><Upload size={14} /> {m['workflows.list.import']()}</Button
			>
			<input
				bind:this={fileInput}
				type="file"
				accept="application/json,.json"
				hidden
				onchange={(e) => {
					const f = e.currentTarget.files?.[0];
					if (f) void importFile(f);
					e.currentTarget.value = '';
				}}
			/>
		{/if}
		{#if workflows?.length}
			<Button variant="outline" onclick={() => exportSome()}
				><Download size={14} /> {m['workflows.list.exportAll']()}</Button
			>
		{/if}
		{#if admin}
			<Button variant="outline" onclick={() => (templating = true)} disabled={!catalog}
				><FileStack size={14} /> {m['workflows.list.fromTemplate']()}</Button
			>
			<Button variant="primary" href={resolve('/workflows/edit')}
				><Plus size={14} /> {m['workflows.list.new']()}</Button
			>
		{/if}
	</div>

	{#if error}
		<p class="wf-error" role="alert">{error}</p>
	{:else if !workflows}
		<p class="wf-dim">{m['workflows.loading']()}</p>
	{:else if !workflows.length}
		<Card>
			<div class="empty">
				<p>{m['workflows.list.empty']()}</p>
				{#if admin}
					<div class="row">
						<Button variant="primary" onclick={() => (templating = true)} disabled={!catalog}
							><FileStack size={14} /> {m['workflows.list.fromTemplate']()}</Button
						>
						<Button variant="outline" href={resolve('/workflows/edit')}
							><Plus size={14} /> {m['workflows.list.new']()}</Button
						>
					</div>
				{/if}
			</div>
		</Card>
	{:else}
		<Card divided>
			{#each shown as w (w.id)}
				{@const errors = w.issues.filter((i) => i.severity === 'error').length}
				{@const manual = w.trigger_types.includes('manual')}
				<div class="item">
					<span class="icon" style:color={w.color ?? undefined}
						><BlockIcon name={firstIcon(w)} size={18} /></span
					>
					<a class="main" href={resolve(`/workflows/edit?id=${w.id}`)}>
						<span class="name">{w.name}</span>
						<span class="sub">{triggerLabels(w) || m['workflows.noTriggers']()}</span>
						{#if w.description}<span class="sub">{w.description}</span>{/if}
					</a>
					<span class="state">
						{#if errors}<span class="wf-badge danger">{m['workflows.issueCount']({ count: errors })}</span
							>{/if}
						{#if w.last_status}
							<span
								class="wf-badge wf-status-{w.last_status}"
								title={w.last_run ? formatDateTime(w.last_run) : ''}>{statusLabel(w.last_status)}</span
							>
						{/if}
						<span class="wf-dim count">{m['workflows.list.runs']({ count: w.run_count })}</span>
					</span>
					<span class="tools">
						{#if manual && canRun}
							<button
								type="button"
								class="wf-icon-btn"
								aria-label={m['workflows.list.run']()}
								title={m['workflows.list.run']()}
								onclick={() => (running = w)}><Play size={15} /></button
							>
						{/if}
						{#if admin}
							<button
								type="button"
								class="wf-icon-btn"
								aria-label={m['workflows.duplicate']()}
								title={m['workflows.duplicate']()}
								onclick={() => copy(w)}><Copy size={15} /></button
							>
						{/if}
						<button
							type="button"
							class="wf-icon-btn"
							aria-label={m['workflows.list.export']()}
							title={m['workflows.list.export']()}
							onclick={() => exportSome([w.id])}><Download size={15} /></button
						>
						{#if admin}
							<button
								type="button"
								class="wf-icon-btn"
								aria-label={m['workflows.remove']()}
								title={m['workflows.remove']()}
								onclick={() => (deleting = w)}><Trash size={15} /></button
							>
						{/if}
						<Toggle
							checked={w.enabled}
							disabled={!admin || (!w.enabled && (errors > 0 || !w.trigger_types.length))}
							ariaLabel={m['workflows.list.toggle']({ name: w.name })}
							onchange={(v) => toggle(w, v)}
						/>
					</span>
				</div>
			{:else}
				<p class="empty wf-dim">{m['workflows.list.noMatch']()}</p>
			{/each}
		</Card>
	{/if}
</div>

{#if templating && catalog}
	<TemplateDialog {catalog} onclose={() => (templating = false)} />
{/if}
{#if running}
	<RunDialog
		workflow={running}
		entity={manualEntity(running)}
		onclose={() => {
			running = null;
			void load();
		}}
	/>
{/if}
<ConfirmDialog
	open={deleting !== null}
	title={m['workflows.list.deleteTitle']()}
	lines={[m['workflows.list.deleteText']({ name: deleting?.name ?? '' })]}
	confirmLabel={m['workflows.remove']()}
	{busy}
	onconfirm={confirmDelete}
	onclose={() => (deleting = null)}
/>

<style>
	.list {
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.toolbar {
		display: flex;
		gap: 8px;
		flex-wrap: wrap;
		align-items: center;
	}
	.search {
		min-width: 200px;
	}
	.spacer {
		flex: 1;
	}
	.item {
		display: flex;
		align-items: center;
		gap: 12px;
		padding: 10px 14px;
		flex-wrap: wrap;
	}
	.icon {
		color: var(--accent-soft);
		display: inline-flex;
	}
	.main {
		flex: 1;
		min-width: 200px;
		display: flex;
		flex-direction: column;
		gap: 2px;
		color: inherit;
		text-decoration: none;
	}
	.main:hover .name {
		text-decoration: underline;
	}
	.name {
		font-weight: 600;
		font-size: 13.5px;
	}
	.sub {
		font-size: 12px;
		color: var(--text-dim);
	}
	.state {
		display: flex;
		gap: 6px;
		align-items: center;
	}
	.count {
		font-size: 11.5px;
	}
	.tools {
		display: flex;
		align-items: center;
		gap: 2px;
	}
	.empty {
		padding: 18px;
		display: flex;
		flex-direction: column;
		gap: 10px;
		align-items: flex-start;
	}
	.row {
		display: flex;
		gap: 8px;
		flex-wrap: wrap;
	}
</style>
