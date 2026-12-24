<script lang="ts">
	// Start a workflow from a template: pick one, answer its questions (which of your fields is
	// "Opened on", how many grams count as low), and continue in the editor. The template only
	// fills the editor; nothing is saved until the workflow is.
	import Trash from '@lucide/svelte/icons/trash-2';
	import Button from '../Button.svelte';
	import Modal from './Modal.svelte';
	import BlockIcon from './BlockIcon.svelte';
	import type { Catalog, Template } from '$lib/api/workflows';
	import * as api from '$lib/api/workflows';
	import { toasts } from '$lib/stores/toasts.svelte';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { extraFieldsHref } from '$lib/settings/params';
	import * as m from '$lib/paraglide/messages';

	let { catalog, onclose }: { catalog: Catalog; onclose: () => void } = $props();

	let list = $state<Template[] | null>(null);
	let chosen = $state<Template | null>(null);
	let params = $state<Record<string, unknown>>({});
	let busy = $state(false);
	let error = $state<string | null>(null);

	$effect(() => {
		const ac = new AbortController();
		api
			.templates(ac.signal)
			.then((t) => (list = t))
			.catch((e) => (error = api.refusal(e).message));
		return () => ac.abort();
	});

	function choose(t: Template) {
		chosen = t;
		params = Object.fromEntries(
			t.parameters.filter((p) => p.default !== undefined).map((p) => [p.key, p.default])
		);
		error = null;
	}

	function fieldOptions(p: Template['parameters'][number]) {
		let fields = catalog.fields[p.entity ?? 'spool'] ?? [];
		fields = fields.filter((f) => f.writable);
		if (p.types?.length) fields = fields.filter((f) => p.types!.includes(f.type));
		return fields;
	}

	async function start() {
		if (!chosen) return;
		busy = true;
		error = null;
		try {
			const checked = await api.useTemplate(chosen.id, $state.snapshot(params));
			sessionStorage.setItem(
				'workflow-draft',
				JSON.stringify({
					name: chosen.name,
					description: chosen.description,
					icon: chosen.icon,
					color: chosen.color,
					definition: checked.definition
				})
			);
			await goto(resolve('/workflows/edit?draft=1'));
		} catch (e) {
			error = api.refusal(e).message;
		} finally {
			busy = false;
		}
	}

	async function removeTemplate(t: Template) {
		try {
			await api.deleteTemplate(t.id);
			list = (list ?? []).filter((x) => x.id !== t.id);
			toasts.success(m['workflows.templates.deleted']());
		} catch (e) {
			toasts.error(api.refusal(e).message);
		}
	}
</script>

<Modal title={chosen ? chosen.name : m['workflows.templates.title']()} wide={!chosen} {onclose}>
	{#if error}<p class="wf-error" role="alert">{error}</p>{/if}
	{#if !chosen}
		{#if !list}
			<p class="wf-dim">{m['workflows.loading']()}</p>
		{:else}
			<div class="grid">
				{#each list as t (t.id)}
					<div class="tpl">
						<button type="button" class="pick" onclick={() => choose(t)}>
							<span class="icon" style:color={t.color ?? undefined}
								><BlockIcon name={t.icon} size={18} /></span
							>
							<span class="text">
								<span class="name">{t.name}</span>
								{#if t.description}<span class="description">{t.description}</span>{/if}
								{#if !t.builtin}<span class="wf-badge">{m['workflows.templates.own']()}</span>{/if}
							</span>
						</button>
						{#if !t.builtin}
							<button
								type="button"
								class="wf-icon-btn"
								aria-label={m['workflows.remove']()}
								onclick={() => removeTemplate(t)}><Trash size={14} /></button
							>
						{/if}
					</div>
				{/each}
			</div>
		{/if}
	{:else}
		{#if chosen.description}<p class="wf-help">{chosen.description}</p>{/if}
		{#each chosen.parameters as p (p.key)}
			<label class="wf-field">
				<span class="wf-label">{p.label}{p.required ? ' *' : ''}</span>
				{#if p.kind === 'field'}
					{@const options = fieldOptions(p)}
					<select
						class="wf-ctl"
						value={String(params[p.key] ?? '')}
						onchange={(e) => (params[p.key] = e.currentTarget.value)}
					>
						<option value="">{m['workflows.choose']()}</option>
						{#each options as f (f.path)}<option value={f.path}>{f.label}</option>{/each}
					</select>
					{#if !options.some((f) => f.extra)}
						<span class="wf-help">
							{m['workflows.templates.noOwnField']()}
							<!-- extraFieldsHref() already resolves against the deploy base path. -->
							<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -->
							<a class="wf-link" href={extraFieldsHref('spool')}>{m['workflows.templates.createField']()}</a>
						</span>
					{/if}
				{:else}
					<input
						class="wf-ctl"
						type="number"
						step={p.kind === 'integer' ? 1 : 'any'}
						value={params[p.key] ?? ''}
						oninput={(e) =>
							(params[p.key] = e.currentTarget.value === '' ? undefined : Number(e.currentTarget.value))}
					/>
				{/if}
			</label>
		{:else}
			<p class="wf-dim">{m['workflows.templates.noQuestions']()}</p>
		{/each}
	{/if}
	{#snippet actions()}
		{#if chosen}
			<Button variant="ghost" onclick={() => (chosen = null)}>{m['workflows.back']()}</Button>
			<Button
				variant="primary"
				disabled={busy ||
					chosen.parameters.some((p) => p.required && (params[p.key] === undefined || params[p.key] === ''))}
				onclick={start}
			>
				{m['workflows.templates.use']()}
			</Button>
		{/if}
	{/snippet}
</Modal>

<style>
	.grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
		gap: 8px;
	}
	.tpl {
		display: flex;
		align-items: flex-start;
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-md);
	}
	.tpl:hover {
		border-color: var(--accent);
	}
	.pick {
		all: unset;
		box-sizing: border-box;
		cursor: pointer;
		flex: 1;
		display: flex;
		gap: 10px;
		padding: 10px;
	}
	.pick:focus-visible {
		outline: 2px solid var(--accent);
	}
	.icon {
		color: var(--accent-soft);
		flex: none;
	}
	.text {
		display: flex;
		flex-direction: column;
		gap: 3px;
		align-items: flex-start;
	}
	.name {
		font-weight: 600;
		font-size: 13px;
	}
	.description {
		font-size: 11.5px;
		color: var(--text-muted);
		line-height: 1.35;
	}
</style>
