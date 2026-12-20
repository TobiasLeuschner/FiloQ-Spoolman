<script lang="ts">
	// Export and import of label designs. Export saves the current design or all of
	// them as one JSON file; import reads such a file, lists what is in it, and adds
	// the ticked designs. Importing only ever adds: existing designs are never
	// replaced (see $lib/labels/transfer).
	import X from '@lucide/svelte/icons/x';
	import Download from '@lucide/svelte/icons/download';
	import Upload from '@lucide/svelte/icons/upload';
	import * as m from '$lib/paraglide/messages';
	import Button from '$components/Button.svelte';
	import Checkbox from '$components/Checkbox.svelte';
	import { labelKind, type LabelDesign } from '$lib/labels/types';
	import { downloadBytes } from '$lib/labels/print';
	import {
		TRANSFER_EXTENSION,
		TransferError,
		parseTransfer,
		serializeDesigns,
		transferFileName,
		type TransferDesign
	} from '$lib/labels/transfer';
	import { labelDesigns } from '$lib/stores/labelDesigns.svelte';
	import { serverInfo } from '$lib/stores/serverInfo.svelte';
	import { toasts } from '$lib/stores/toasts.svelte';

	interface Props {
		open: boolean;
		/** The design open in the editor, offered for a single-design export. */
		current: LabelDesign | null;
		/** Called with the designs just imported. */
		onimported: (designs: LabelDesign[]) => void;
		onclose: () => void;
	}

	let { open, current, onimported, onclose }: Props = $props();

	let scope = $state<'current' | 'all'>('current');
	let fileInput = $state<HTMLInputElement | null>(null);
	let pending = $state<{ file: string; designs: TransferDesign[]; skipped: number } | null>(null);
	let picked = $state<boolean[]>([]);
	let readError = $state('');
	let importing = $state(false);

	const pickedCount = $derived(picked.filter(Boolean).length);

	// Start fresh each time the dialog opens.
	$effect(() => {
		if (open) {
			scope = current ? 'current' : 'all';
			pending = null;
			picked = [];
			readError = '';
		}
	});

	function exportDesigns() {
		const designs = scope === 'current' && current ? [current] : labelDesigns.designs;
		if (designs.length === 0) return;
		const plain = $state.snapshot(designs) as LabelDesign[];
		const text = serializeDesigns(plain, serverInfo.version || undefined);
		downloadBytes(new TextEncoder().encode(text), transferFileName(plain), 'application/json');
	}

	function kindName(d: TransferDesign): string {
		const kind = labelKind(d);
		return kind === 'filament'
			? m['labels.typeFilament']()
			: kind === 'location'
				? m['labels.typeLocation']()
				: m['labels.typeSpool']();
	}

	function errorText(e: unknown): string {
		if (e instanceof TransferError) {
			switch (e.code) {
				case 'notJson':
					return m['labels.transfer.errorNotJson']();
				case 'newerVersion':
					return m['labels.transfer.errorNewer']();
				case 'empty':
					return m['labels.transfer.errorEmpty']();
				default:
					return m['labels.transfer.errorNotDesigns']();
			}
		}
		return m['labels.transfer.errorNotDesigns']();
	}

	async function readFile(e: Event) {
		const input = e.currentTarget as HTMLInputElement;
		const file = input.files?.[0];
		input.value = '';
		if (!file) return;
		readError = '';
		pending = null;
		try {
			const { designs, skipped } = parseTransfer(await file.text());
			pending = { file: file.name, designs, skipped };
			picked = designs.map(() => true);
		} catch (err) {
			readError = errorText(err);
		}
	}

	async function runImport() {
		if (!pending || pickedCount === 0) return;
		// A plain copy: the parsed designs sit in reactive state, whose proxies
		// structuredClone (used when preparing the import) can't copy.
		const chosen = ($state.snapshot(pending.designs) as TransferDesign[]).filter((_, i) => picked[i]);
		importing = true;
		try {
			const added = await labelDesigns.importDesigns(chosen);
			toasts.success(m['labels.transfer.imported']({ count: added.length }));
			onimported(added);
		} catch (err) {
			console.error('Failed to import label designs', err);
			toasts.error(m['labels.storeFailed']());
		} finally {
			importing = false;
		}
	}

	let dialog = $state<HTMLDivElement | null>(null);
	let opener: HTMLElement | null = null;
	$effect(() => {
		if (open) {
			opener ??= document.activeElement as HTMLElement | null;
			dialog?.focus();
		} else if (opener) {
			opener.focus();
			opener = null;
		}
	});
</script>

<svelte:window
	onkeydown={(e) => {
		if (open && e.key === 'Escape') onclose();
	}}
/>

{#if open}
	<div class="overlay">
		<button class="backdrop" tabindex="-1" aria-hidden="true" onclick={onclose}></button>
		<div
			class="dialog"
			role="dialog"
			aria-modal="true"
			aria-labelledby="transfer-title"
			tabindex="-1"
			bind:this={dialog}
		>
			<div class="head">
				<span class="title" id="transfer-title">{m['labels.transfer.title']()}</span>
				<button class="x" onclick={onclose} aria-label={m['buttons.close']()}><X size={16} /></button>
			</div>
			<div class="body">
				<section aria-labelledby="transfer-export">
					<div class="section" id="transfer-export">{m['labels.transfer.exportHead']()}</div>
					<p class="hint">{m['labels.transfer.exportHint']()}</p>
					<div class="seg" role="radiogroup" aria-label={m['labels.transfer.exportHead']()}>
						<button
							role="radio"
							aria-checked={scope === 'current'}
							class:active={scope === 'current'}
							disabled={!current}
							onclick={() => (scope = 'current')}
							>{current
								? m['labels.transfer.scopeCurrent']({ name: current.name })
								: m['labels.transfer.scopeCurrentNone']()}</button
						>
						<button
							role="radio"
							aria-checked={scope === 'all'}
							class:active={scope === 'all'}
							disabled={labelDesigns.designs.length === 0}
							onclick={() => (scope = 'all')}
							>{m['labels.transfer.scopeAll']({ count: labelDesigns.designs.length })}</button
						>
					</div>
					<div class="actions">
						<Button
							onclick={exportDesigns}
							disabled={scope === 'current' ? !current : labelDesigns.designs.length === 0}
							><Download size={15} /> {m['labels.transfer.download']()}</Button
						>
					</div>
				</section>

				<section aria-labelledby="transfer-import">
					<div class="section" id="transfer-import">{m['labels.transfer.importHead']()}</div>
					<p class="hint">{m['labels.transfer.importHint']()}</p>
					<input
						class="file"
						type="file"
						accept={`${TRANSFER_EXTENSION},.json,application/json`}
						bind:this={fileInput}
						onchange={readFile}
						data-testid="label-import-file"
					/>
					<div class="actions start">
						<Button variant="outline" onclick={() => fileInput?.click()}
							><Upload size={15} /> {m['labels.transfer.chooseFile']()}</Button
						>
						{#if pending}<span class="file-name">{pending.file}</span>{/if}
					</div>

					{#if readError}
						<p class="error" role="alert">{readError}</p>
					{/if}

					{#if pending}
						{#if pending.skipped > 0}
							<p class="warn">{m['labels.transfer.skipped']({ count: pending.skipped })}</p>
						{/if}
						<ul class="list">
							{#each pending.designs as d, i (i)}
								<li>
									<Checkbox
										bind:checked={picked[i]}
										label={`${d.name} · ${d.label.w} × ${d.label.h} mm · ${kindName(d)}`}
									/>
								</li>
							{/each}
						</ul>
						<div class="actions">
							<Button onclick={runImport} disabled={importing || pickedCount === 0}
								>{m['labels.transfer.importButton']({ count: pickedCount })}</Button
							>
						</div>
					{/if}
				</section>
			</div>
		</div>
	</div>
{/if}

<style>
	.overlay {
		position: fixed;
		inset: 0;
		background: rgba(0, 0, 0, 0.6);
		z-index: 60;
		display: flex;
		align-items: flex-start;
		justify-content: center;
		padding: 6vh 16px 16px;
	}
	.backdrop {
		position: fixed;
		inset: 0;
		border: none;
		margin: 0;
		padding: 0;
		background: transparent;
		cursor: default;
	}
	.dialog {
		position: relative;
		z-index: 1;
		width: 520px;
		max-width: 100%;
		max-height: 88vh;
		display: flex;
		flex-direction: column;
		background: var(--bg);
		border: 1px solid var(--border-strong);
		border-radius: var(--radius-xl);
		box-shadow: 0 20px 60px rgba(0, 0, 0, 0.6);
		overflow: hidden;
	}
	.head {
		display: flex;
		align-items: center;
		gap: 10px;
		padding: 16px 20px 0;
	}
	.title {
		font-weight: 700;
		font-size: 15px;
	}
	.x {
		margin-left: auto;
		color: var(--text-dim);
		cursor: pointer;
		padding: 4px 8px;
		background: none;
		border: none;
		display: inline-flex;
	}
	.x:hover {
		color: var(--text);
	}
	.body {
		padding: 4px 20px 20px;
		overflow-y: auto;
	}
	section + section {
		margin-top: 8px;
		padding-top: 4px;
		border-top: 1px solid var(--border);
	}
	.section {
		margin-top: 14px;
		font-size: 13px;
		font-weight: 600;
	}
	.hint {
		margin: 4px 0 10px;
		font-size: 12px;
		line-height: 1.4;
		color: var(--text-dim);
	}
	.seg {
		display: flex;
		border: 1px solid var(--border-strong);
		border-radius: 7px;
		overflow: hidden;
	}
	.seg button {
		flex: 1 1 0;
		min-width: 0;
		padding: 7px 12px;
		border: none;
		background: none;
		color: var(--text-dim);
		font: inherit;
		font-size: 12.5px;
		cursor: pointer;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.seg button + button {
		border-left: 1px solid var(--border-strong);
	}
	.seg button.active {
		background: var(--accent-wash);
		color: var(--accent-soft);
		font-weight: 600;
	}
	.seg button:disabled {
		cursor: default;
		opacity: 0.5;
	}
	.actions {
		display: flex;
		align-items: center;
		justify-content: flex-end;
		gap: 10px;
		margin-top: 12px;
	}
	.actions.start {
		justify-content: flex-start;
		margin-top: 0;
	}
	.file {
		display: none;
	}
	.file-name {
		font-size: 12px;
		color: var(--text-dim);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		min-width: 0;
	}
	.list {
		list-style: none;
		margin: 10px 0 0;
		padding: 0;
		max-height: 240px;
		overflow-y: auto;
	}
	.error,
	.warn {
		margin: 10px 0 0;
		font-size: 12.5px;
		line-height: 1.4;
	}
	.error {
		color: var(--danger);
	}
	.warn {
		color: var(--text-muted);
	}
</style>
