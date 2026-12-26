<script lang="ts">
	import { untrack } from 'svelte';
	import { page } from '$app/stores';
	import Button from '$components/Button.svelte';
	import LabelDesigner from '$components/labels/LabelDesigner.svelte';
	import PrintLayoutPanel from '$components/labels/PrintLayoutPanel.svelte';
	import NewDesignDialog from '$components/labels/NewDesignDialog.svelte';
	import TransferDialog from '$components/labels/TransferDialog.svelte';
	import { switchDesignKind, type LabelPreset } from '$lib/labels/presets';
	import { labelDesigns } from '$lib/stores/labelDesigns.svelte';
	import { toasts } from '$lib/stores/toasts.svelte';
	import type { LabelDesign } from '$lib/labels/types';
	import * as m from '$lib/paraglide/messages';
	import Plus from '@lucide/svelte/icons/plus';
	import ArrowUpDown from '@lucide/svelte/icons/arrow-up-down';
	import Star from '@lucide/svelte/icons/star';

	// Spool ids to pre-select in the print tab (deep-link, e.g. /labels?spools=1,2).
	const preselected = $derived(
		($page.url.searchParams.get('spools') ?? '')
			.split(',')
			.map((s) => parseInt(s, 10))
			.filter((n) => Number.isFinite(n))
	);

	let selectedId = $state<string | null>(null);
	let working = $state<LabelDesign | null>(null);
	// Deep-linking with ?spools=… lands straight on the Print tab.
	let tab = $state<'design' | 'print'>(untrack(() => preselected).length > 0 ? 'print' : 'design');
	let saving = $state(false);
	let savedSnapshot = $state('');

	// Keep-alive: once a tab has been visited, keep it mounted (just hidden) so
	// switching tabs doesn't reset its local state (selected spools, search, etc).
	let visitedDesign = $state(untrack(() => tab) === 'design');
	let visitedPrint = $state(untrack(() => tab) === 'print');
	$effect(() => {
		if (tab === 'design') visitedDesign = true;
		else visitedPrint = true;
	});

	// Sent here again with other spools while the page is still open (the route
	// doesn't remount for a new query): show those, not the ones from before.
	const preselectedKey = $derived(preselected.join(','));
	let seenKey = untrack(() => preselectedKey);
	$effect(() => {
		if (preselectedKey === seenKey) return;
		seenKey = preselectedKey;
		if (preselected.length > 0) tab = 'print';
	});

	$effect(() => {
		void labelDesigns.load().then(() => {
			if (selectedId === null && labelDesigns.designs.length > 0) {
				// The chosen default design, or the first one when none is chosen.
				selectDesign((labelDesigns.defaultDesign ?? labelDesigns.designs[0]).id);
			} else if (labelDesigns.designs.length === 0 && untrack(() => preselected).length > 0) {
				// Sent here to print (e.g. "Add & print label") with nothing to print with
				// yet: offer the design picker at once instead of a blank page.
				pickerOpen = true;
			}
		});
	});

	function clone(d: LabelDesign): LabelDesign {
		return structuredClone($state.snapshot(d)) as LabelDesign;
	}

	function selectDesign(id: string) {
		const d = labelDesigns.designs.find((x) => x.id === id);
		if (!d) return;
		selectedId = id;
		working = clone(d);
		savedSnapshot = JSON.stringify(working);
	}

	const dirty = $derived(working !== null && JSON.stringify(working) !== savedSnapshot);

	let pickerOpen = $state(false);
	let transferOpen = $state(false);

	/** After an import, open the first imported design so the result is in view. */
	function onImported(added: LabelDesign[]) {
		transferOpen = false;
		if (added.length > 0 && !dirty) selectDesign(added[0].id);
	}

	/**
	 * Run a change to the stored designs, reporting a failure instead of swallowing
	 * it. The store writes nothing when it can't read the current list first, so a
	 * failure always means nothing was changed.
	 */
	async function guarded(what: string, action: () => Promise<void>): Promise<void> {
		try {
			await action();
		} catch (e) {
			console.error(`Failed to ${what} label design`, e);
			toasts.error(m['labels.storeFailed']());
		}
	}

	function presetName(preset: LabelPreset): string {
		const size = { w: preset.w, h: preset.h };
		return preset.kind === 'location' ? m['labels.presetLocationName'](size) : m['labels.presetName'](size);
	}

	/** Create the design picked in the "New" dialog: a thermal preset, or the default. */
	async function createDesign(preset: LabelPreset | null) {
		pickerOpen = false;
		await guarded('create', async () => {
			const d = await labelDesigns.create(preset ? { preset, name: presetName(preset) } : undefined);
			selectDesign(d.id);
			// With spools waiting to be printed, stay on Print: the new design is a
			// ready-to-use default, and the Design tab is one click away.
			tab = preselected.length > 0 ? 'print' : 'design';
		});
	}
	async function duplicate() {
		const id = selectedId;
		if (!id) return;
		await guarded('duplicate', async () => {
			const d = await labelDesigns.duplicate(id);
			if (d) selectDesign(d.id);
		});
	}
	async function remove() {
		const id = selectedId;
		if (!id) return;
		if (!confirm(m['labels.deleteConfirm']())) return;
		await guarded('delete', async () => {
			await labelDesigns.remove(id);
			selectedId = null;
			working = null;
			if (labelDesigns.designs.length > 0) selectDesign(labelDesigns.designs[0].id);
		});
	}
	const isDefault = $derived(selectedId !== null && selectedId === labelDesigns.defaultId);
	async function toggleDefault() {
		const id = selectedId;
		if (!id) return;
		try {
			await labelDesigns.setDefault(isDefault ? null : id);
		} catch (e) {
			console.error('Failed to set the default label design', e);
			toasts.error(m['labels.storeFailed']());
		}
	}

	async function save() {
		if (!working) return;
		const design = clone(working);
		const snapshot = JSON.stringify(working);
		saving = true;
		await guarded('save', async () => {
			await labelDesigns.save(design);
			savedSnapshot = snapshot;
		});
		saving = false;
	}
</script>

<svelte:head>
	<title>{m['documentTitle.labels.list']()}</title>
</svelte:head>

<NewDesignDialog open={pickerOpen} onpick={createDesign} onclose={() => (pickerOpen = false)} />
<TransferDialog
	open={transferOpen}
	current={labelDesigns.designs.find((d) => d.id === selectedId) ?? null}
	onimported={onImported}
	onclose={() => (transferOpen = false)}
/>

<div class="page scroll-y">
	<div class="wrap">
		<div class="title">{m['labels.designerTitle']()}</div>
		<div class="subtitle">{m['labels.designerDesc']()}</div>

		<div class="toolbar">
			<select
				aria-label={m['labels.selectDesign']()}
				value={selectedId ?? ''}
				onchange={(e) => selectDesign(e.currentTarget.value)}
				disabled={labelDesigns.designs.length === 0}
			>
				{#if labelDesigns.designs.length === 0}
					<option value="">{m['labels.noDesignsOption']()}</option>
				{/if}
				{#each labelDesigns.designs as d (d.id)}
					<option value={d.id}
						>{d.id === labelDesigns.defaultId ? m['labels.defaultOption']({ name: d.name }) : d.name}</option
					>
				{/each}
			</select>

			{#if working}
				<input class="name" bind:value={working.name} placeholder={m['labels.designName']()} />
			{/if}

			<div class="spacer"></div>

			<Button variant="outline" onclick={() => (pickerOpen = true)}
				><Plus size={15} /> {m['labels.new']()}</Button
			>
			<Button variant="outline" onclick={() => (transferOpen = true)}
				><ArrowUpDown size={15} /> {m['labels.transfer.open']()}</Button
			>
			{#if working}
				<Button
					variant="outline"
					onclick={toggleDefault}
					title={isDefault ? m['labels.defaultUnsetHint']() : m['labels.defaultSetHint']()}
					><Star size={15} fill={isDefault ? 'currentColor' : 'none'} />
					{isDefault ? m['labels.isDefault']() : m['labels.makeDefault']()}</Button
				>
				<Button variant="outline" onclick={duplicate}>{m['labels.duplicate']()}</Button>
				<Button variant="outline" onclick={remove}>{m['buttons.delete']()}</Button>
				<Button onclick={save} disabled={saving || !dirty}
					>{saving ? m['labels.saving']() : dirty ? m['buttons.save']() : m['labels.saved']()}</Button
				>
			{/if}
		</div>

		{#if working}
			<div class="type-row">
				<span class="type-label">{m['labels.labelType']()}</span>
				<div class="seg">
					<button
						class:active={(working.kind ?? 'spool') === 'spool'}
						onclick={() => working && switchDesignKind(working, 'spool')}>{m['labels.typeSpool']()}</button
					>
					<button
						class:active={working.kind === 'filament'}
						onclick={() => working && switchDesignKind(working, 'filament')}
						>{m['labels.typeFilament']()}</button
					>
					<button
						class:active={working.kind === 'location'}
						onclick={() => working && switchDesignKind(working, 'location')}
						>{m['labels.typeLocation']()}</button
					>
				</div>
				<span class="type-hint">{m['labels.typeHint']()}</span>
			</div>

			<div class="tabs">
				<button class:active={tab === 'design'} onclick={() => (tab = 'design')}
					>{m['labels.tabDesign']()}</button
				>
				<button class:active={tab === 'print'} onclick={() => (tab = 'print')}
					>{m['labels.tabPrint']()}</button
				>
			</div>

			{#if visitedDesign}
				<div class:hidden={tab !== 'design'}>
					<LabelDesigner bind:design={working} />
				</div>
			{/if}
			{#if visitedPrint}
				<div class:hidden={tab !== 'print'}>
					{#key preselectedKey}
						<PrintLayoutPanel design={working} {preselected} />
					{/key}
				</div>
			{/if}
		{:else}
			<div class="blank">
				<p>{m['labels.blank']()}</p>
				<div class="blank-actions">
					<Button onclick={() => (pickerOpen = true)}><Plus size={15} /> {m['labels.createFirst']()}</Button>
					<Button variant="outline" onclick={() => (transferOpen = true)}
						>{m['labels.transfer.importExisting']()}</Button
					>
				</div>
			</div>
		{/if}
	</div>
</div>

<style>
	.page {
		flex: 1;
		min-height: 0;
	}
	.wrap {
		max-width: 1040px;
		margin: 0 auto;
		padding: 28px 24px 60px;
	}
	.title {
		font-size: 20px;
		font-weight: 600;
	}
	.subtitle {
		color: var(--text-dim);
		font-size: 13px;
		margin: 6px 0 20px;
		max-width: 640px;
		line-height: 1.5;
	}
	.toolbar {
		display: flex;
		align-items: center;
		gap: 10px;
		margin-bottom: 18px;
		flex-wrap: wrap;
	}
	.toolbar select,
	.name {
		border: 1px solid var(--border-strong);
		background: none;
		border-radius: 7px;
		padding: 8px 10px;
		color: var(--text);
		font-size: 13px;
		font-family: inherit;
	}
	.name {
		flex: 1;
		min-width: 160px;
		max-width: 280px;
	}
	.toolbar select:focus,
	.name:focus {
		outline: none;
		border-color: var(--accent);
	}
	.spacer {
		flex: 1;
	}
	.type-row {
		display: flex;
		align-items: center;
		gap: 12px;
		flex-wrap: wrap;
		margin-bottom: 16px;
	}
	.type-label {
		font-size: 12px;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-dim);
	}
	.type-row .seg {
		display: flex;
		border: 1px solid var(--border-strong);
		border-radius: 7px;
		overflow: hidden;
	}
	.type-row .seg button {
		background: none;
		border: none;
		color: var(--text-dim);
		padding: 6px 14px;
		font-size: 12.5px;
		cursor: pointer;
	}
	.type-row .seg button.active {
		background: var(--accent-wash);
		color: var(--accent-soft);
		font-weight: 600;
	}
	.type-hint {
		font-size: 11.5px;
		color: var(--text-dim);
		flex: 1;
		min-width: 180px;
	}
	.tabs {
		display: flex;
		gap: 4px;
		margin-bottom: 20px;
		border-bottom: 1px solid var(--border);
	}
	.tabs button {
		background: none;
		border: none;
		border-bottom: 2px solid transparent;
		color: var(--text-dim);
		padding: 8px 14px;
		font-size: 13px;
		cursor: pointer;
		margin-bottom: -1px;
	}
	.tabs button.active {
		color: var(--accent-soft);
		border-bottom-color: var(--accent);
		font-weight: 600;
	}
	.hidden {
		display: none;
	}
	.blank-actions {
		display: flex;
		flex-wrap: wrap;
		justify-content: center;
		gap: 10px;
	}
	.blank {
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 16px;
		padding: 80px 0;
		color: var(--text-dim);
	}

	/* iOS browsers zoom the page when a field under 16px is focused. Only on touch devices
	   running iOS: -webkit-touch-callout is supported by iOS WebKit alone. */
	@media (pointer: coarse) {
		@supports (-webkit-touch-callout: none) {
			.toolbar select,
			.name {
				font-size: 16px;
			}
		}
	}
</style>
