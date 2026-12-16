<script lang="ts">
	/* eslint-disable svelte/no-navigation-without-resolve --
	   The template hrefs are API download URLs, not app routes. */
	// CSV import in three steps: pick a file, check how its columns map and what each line
	// would do (a dry run on the server), then import. Nothing is written before the last
	// step, and the import can be reverted from the journal afterwards.
	import Card from '../Card.svelte';
	import Button from '../Button.svelte';
	import Checkbox from '../Checkbox.svelte';
	import ConfirmDialog from '../ConfirmDialog.svelte';
	import Upload from '@lucide/svelte/icons/upload';
	import Download from '@lucide/svelte/icons/download';
	import * as api from '$lib/api/dataTransfer';
	import { HttpError } from '$lib/api/http';
	import { getSettings, parseSetting, setSetting } from '$lib/api/settings';
	import { toasts } from '$lib/stores/toasts.svelte';
	import { keyPart } from '$lib/utils/messageKey';
	import * as m from '$lib/paraglide/messages';

	let { onimported }: { onimported?: (batchId: number) => void } = $props();

	const MAX_BYTES = 10 * 1024 * 1024;
	const TAB = '\t';
	const messages = m as unknown as Record<string, (() => string) | undefined>;
	const entityLabel = (e: string) => messages[`data.entity.${e}`]?.() ?? e;
	const actionLabel = (a: string) => messages[`data.import.action.${keyPart(a)}`]?.() ?? a;

	type Template = {
		entity: api.ImportEntity;
		mapping: Record<string, string>;
		options: Partial<api.ImportOptions>;
	};

	let step = $state<1 | 2 | 3>(1);
	let entity = $state<api.ImportEntity>('spool');
	let file = $state<File | null>(null);
	let content = $state('');
	let dragging = $state(false);
	let options = $state<Omit<api.ImportOptions, 'entity' | 'mapping' | 'filename'>>({
		delimiter: 'auto',
		encoding: 'auto',
		number_format: 'auto',
		date_format: 'auto',
		weight_unit: 'g',
		time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
		on_existing: 'update',
		create_missing: true,
		skip_invalid: false
	});
	let mapping = $state<Record<string, string>>({});
	let targets = $state<api.ImportTarget[]>([]);
	let result = $state<api.ImportResult | null>(null);
	let busy = $state(false);
	let error = $state('');
	let confirming = $state(false);
	let showAll = $state(false);
	let templates = $state<Record<string, Template>>({});
	let templateName = $state('');

	$effect(() => {
		const ctl = new AbortController();
		api
			.targets(entity, ctl.signal)
			.then((t) => (targets = t))
			.catch(() => {});
		return () => ctl.abort();
	});
	$effect(() => {
		const ctl = new AbortController();
		getSettings(ctl.signal)
			.then((s) => (templates = parseSetting<Record<string, Template>>(s['import_templates'], {})))
			.catch(() => {});
		return () => ctl.abort();
	});

	async function pick(f: File | null | undefined) {
		error = '';
		if (!f) return;
		if (f.size > MAX_BYTES) {
			error = m['data.import.tooLarge']();
			return;
		}
		file = f;
		content = api.toBase64(new Uint8Array(await f.arrayBuffer()));
		mapping = {};
		result = null;
		await check(true);
	}

	function request(auto: boolean): api.ImportOptions {
		return { ...options, entity, filename: file?.name, mapping: auto ? null : mapping };
	}

	function failure(e: unknown): string {
		return e instanceof Error ? e.message : String(e);
	}

	/** The dry run. `auto` lets the server map the columns by their names. */
	async function check(auto = false) {
		if (!content) return;
		busy = true;
		error = '';
		try {
			result = await api.preview(content, request(auto));
			mapping = { ...result.mapping };
			for (const h of result.headers) if (!(h in mapping)) mapping[h] = '';
			step = 2;
		} catch (e) {
			error = failure(e);
		} finally {
			busy = false;
		}
	}

	async function runImport() {
		confirming = false;
		busy = true;
		error = '';
		try {
			result = await api.run(content, request(false));
			step = 3;
			toasts.success(m['data.import.done']());
			if (result.batch_id) onimported?.(result.batch_id);
		} catch (e) {
			if (e instanceof HttpError && e.status === 422 && e.body && 'rows' in e.body) {
				result = e.body as unknown as api.ImportResult;
				error = m['data.import.refused']();
			} else error = failure(e);
		} finally {
			busy = false;
		}
	}

	function reset() {
		step = 1;
		file = null;
		content = '';
		result = null;
		mapping = {};
		error = '';
	}

	function applyTemplate(name: string) {
		const t = templates[name];
		if (!t) return;
		entity = t.entity;
		options = { ...options, ...t.options };
		mapping = { ...mapping, ...t.mapping };
		void check(false);
	}

	async function saveTemplate() {
		const name = templateName.trim();
		if (!name) return;
		const { time_zone, ...rest } = options;
		void time_zone;
		const next = { ...templates, [name]: { entity, mapping: { ...mapping }, options: rest } };
		try {
			await setSetting('import_templates', next);
			templates = next;
			templateName = '';
			toasts.success(m['data.import.templateSaved']());
		} catch (e) {
			toasts.error(failure(e));
		}
	}

	let errorsCount = $derived(result?.summary.error ?? 0);
	let writes = $derived((result?.summary.create ?? 0) + (result?.summary.update ?? 0));
	let shownRows = $derived(
		(result?.rows ?? [])
			.filter((r) => showAll || r.action === 'error' || r.warnings.length > 0 || r.action !== 'unchanged')
			.slice(0, showAll ? 1000 : 200)
	);

	function show(v: unknown): string {
		if (v === null || v === undefined || v === '') return '—';
		return typeof v === 'object' ? JSON.stringify(v) : String(v);
	}
</script>

<div class="steps" aria-label={m['data.import.steps']()}>
	{#each [m['data.import.step1'](), m['data.import.step2'](), m['data.import.step3']()] as label, i (i)}
		<span class="step" class:current={step === i + 1} aria-current={step === i + 1 ? 'step' : undefined}
			>{i + 1}. {label}</span
		>
	{/each}
</div>

{#if error}<p class="error" role="alert">{error}</p>{/if}

{#if step === 1}
	<Card>
		<div class="pad">
			<label class="field">
				<span class="field-label">{m['data.import.entity']()}</span>
				<select class="ctl" bind:value={entity}>
					{#each api.IMPORT_ENTITIES as e (e)}<option value={e}>{entityLabel(e)}</option>{/each}
				</select>
			</label>

			<label
				class="drop"
				class:dragging
				ondragover={(e) => {
					e.preventDefault();
					dragging = true;
				}}
				ondragleave={() => (dragging = false)}
				ondrop={(e) => {
					e.preventDefault();
					dragging = false;
					void pick(e.dataTransfer?.files[0]);
				}}
			>
				<Upload size={20} />
				<span>{busy ? m['data.import.reading']() : m['data.import.drop']()}</span>
				<input
					type="file"
					accept=".csv,.tsv,.txt,text/csv"
					onchange={(e) => pick(e.currentTarget.files?.[0])}
				/>
			</label>

			<p class="hint">
				{m['data.import.templateHint']()}
				<a href={api.templateUrl(entity, 'comma')} download><Download size={12} /> CSV (,)</a>
				<a href={api.templateUrl(entity, 'semicolon')} download><Download size={12} /> CSV (;)</a>
			</p>

			{#if Object.keys(templates).length}
				<label class="field">
					<span class="field-label">{m['data.import.useTemplate']()}</span>
					<select class="ctl" onchange={(e) => applyTemplate(e.currentTarget.value)} disabled={!content}>
						<option value="">—</option>
						{#each Object.keys(templates) as name (name)}<option value={name}>{name}</option>{/each}
					</select>
				</label>
			{/if}
		</div>
	</Card>
{/if}

{#if step >= 2 && result}
	<Card>
		<div class="pad">
			<div class="file-line">
				<strong>{file?.name}</strong>
				<span class="dim">
					{m['data.import.detected']({
						rows: result.total_rows,
						encoding: result.encoding,
						delimiter: result.delimiter === TAB ? 'Tab' : result.delimiter,
						numbers: result.number_format
					})}
				</span>
				{#if step === 2}<button class="link" onclick={reset}>{m['data.import.otherFile']()}</button>{/if}
			</div>

			{#if step === 2}
				<h3>{m['data.import.mapping']()}</h3>
				<div class="mapping">
					{#each result.headers as h (h)}
						<label class="map-row">
							<span class="col">{h}</span>
							<span class="arrow" aria-hidden="true">→</span>
							<select class="ctl" bind:value={mapping[h]}>
								<option value="">{m['data.import.ignore']()}</option>
								{#each targets as t (t.key)}<option value={t.key}>{t.label}</option>{/each}
								{#if mapping[h]?.startsWith('extra.') && !targets.some((t) => t.key === mapping[h])}
									<option value={mapping[h]}>{mapping[h]}</option>
								{/if}
							</select>
						</label>
					{/each}
				</div>

				<details class="options">
					<summary>{m['data.import.options']()}</summary>
					<div class="grid">
						<label class="field">
							<span class="field-label">{m['data.import.delimiter']()}</span>
							<select class="ctl" bind:value={options.delimiter}>
								<option value="auto">{m['data.import.auto']()}</option>
								<option value=",">,</option>
								<option value=";">;</option>
								<option value={TAB}>Tab</option>
								<option value="|">|</option>
							</select>
						</label>
						<label class="field">
							<span class="field-label">{m['data.import.encoding']()}</span>
							<select class="ctl" bind:value={options.encoding}>
								<option value="auto">{m['data.import.auto']()}</option>
								{#each ['utf-8', 'windows-1252', 'iso-8859-1', 'utf-16'] as enc (enc)}<option value={enc}
										>{enc}</option
									>{/each}
							</select>
						</label>
						<label class="field">
							<span class="field-label">{m['data.import.numbers']()}</span>
							<select class="ctl" bind:value={options.number_format}>
								<option value="auto">{m['data.import.auto']()}</option>
								<option value="de">1.234,5</option>
								<option value="en">1,234.5</option>
							</select>
						</label>
						<label class="field">
							<span class="field-label">{m['data.import.dates']()}</span>
							<select class="ctl" bind:value={options.date_format}>
								<option value="auto">{m['data.import.auto']()}</option>
								<option value="dmy">31.12.2026</option>
								<option value="mdy">12/31/2026</option>
								<option value="ymd">2026-12-31</option>
							</select>
						</label>
						<label class="field">
							<span class="field-label">{m['data.import.weightUnit']()}</span>
							<select class="ctl" bind:value={options.weight_unit}>
								<option value="g">g</option>
								<option value="kg">kg</option>
							</select>
						</label>
						<label class="field">
							<span class="field-label">{m['data.import.existing']()}</span>
							<select class="ctl" bind:value={options.on_existing}>
								<option value="update">{m['data.import.existingUpdate']()}</option>
								<option value="skip">{m['data.import.existingSkip']()}</option>
								<option value="create">{m['data.import.existingCreate']()}</option>
							</select>
						</label>
					</div>
					<Checkbox label={m['data.import.createMissing']()} bind:checked={options.create_missing} />
					<Checkbox label={m['data.import.skipInvalid']()} bind:checked={options.skip_invalid} />
				</details>

				<div class="template-save">
					<input
						class="ctl"
						bind:value={templateName}
						placeholder={m['data.import.templateName']()}
						aria-label={m['data.import.templateName']()}
						maxlength="64"
					/>
					<Button variant="outline" disabled={!templateName.trim()} onclick={saveTemplate}>
						{m['data.import.saveTemplate']()}
					</Button>
					<span class="spacer"></span>
					<Button variant="outline" disabled={busy} onclick={() => check(false)}>
						{m['data.import.recheck']()}
					</Button>
				</div>
			{/if}

			<h3>{step === 3 ? m['data.import.resultTitle']() : m['data.import.previewTitle']()}</h3>
			<div class="summary">
				{#each Object.entries(result.summary) as [action, count] (action)}
					<span class="pill pill-{action}">{actionLabel(action)}: {count}</span>
				{/each}
				{#each Object.entries(result.references_created) as [kind, count] (kind)}
					{#if count}<span class="pill"
							>{m['data.import.refsCreated']({ kind: entityLabel(kind), count })}</span
						>{/if}
				{/each}
			</div>
			{#if result.ignored_columns.length}
				<p class="dim small">{m['data.import.ignored']({ columns: result.ignored_columns.join(', ') })}</p>
			{/if}

			<div class="rows-head">
				<Checkbox label={m['data.import.showAll']()} bind:checked={showAll} />
			</div>
			<div class="table-wrap">
				<table>
					<thead>
						<tr>
							<th>{m['data.import.line']()}</th>
							<th>{m['data.import.actionCol']()}</th>
							<th>{m['data.import.object']()}</th>
							<th>{m['data.import.details']()}</th>
						</tr>
					</thead>
					<tbody>
						{#each shownRows as r (r.line)}
							<tr class="r-{r.action}">
								<td class="num">{r.line}</td>
								<td>{actionLabel(r.action)}</td>
								<td
									>{r.label ?? '—'}{#if r.entity_id != null}<span class="dim">&nbsp;#{r.entity_id}</span
										>{/if}</td
								>
								<td>
									{#each r.errors as e, i (i)}<div class="err">{e}</div>{/each}
									{#each r.warnings as w, i (i)}<div class="warn">{w}</div>{/each}
									{#each Object.entries(r.changes) as [field, [from, to]] (field)}
										<div class="chg"><span class="dim">{field}:</span> {show(from)} → {show(to)}</div>
									{/each}
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
			{#if result.rows_truncated}<p class="dim small">{m['data.import.truncated']()}</p>{/if}

			<div class="foot">
				{#if step === 2}
					<Button variant="ghost" onclick={reset}>{m['data.cancel']()}</Button>
					<Button
						disabled={busy || writes === 0 || (errorsCount > 0 && !options.skip_invalid)}
						onclick={() => (confirming = true)}
					>
						{m['data.import.run']({ count: writes })}
					</Button>
				{:else}
					<Button onclick={reset}>{m['data.import.another']()}</Button>
				{/if}
			</div>
			{#if step === 2 && errorsCount > 0 && !options.skip_invalid}
				<p class="dim small">{m['data.import.fixErrors']()}</p>
			{/if}
		</div>
	</Card>
{/if}

<ConfirmDialog
	open={confirming}
	title={m['data.import.confirmTitle']()}
	lines={[
		m['data.import.confirmBody']({
			create: result?.summary.create ?? 0,
			update: result?.summary.update ?? 0,
			entity: entityLabel(entity)
		}),
		m['data.import.confirmRevert']()
	]}
	confirmLabel={m['data.import.confirm']()}
	onconfirm={runImport}
	onclose={() => (confirming = false)}
	{busy}
/>

<style>
	.steps {
		display: flex;
		gap: 16px;
		flex-wrap: wrap;
		font-size: 12.5px;
		color: var(--text-dim);
		margin-bottom: 12px;
	}
	.step.current {
		color: var(--text);
		font-weight: 600;
	}
	.pad {
		padding: 14px 16px;
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 3px;
		min-width: 0;
	}
	.field-label {
		font-size: 11.5px;
		color: var(--text-dim);
	}
	.ctl {
		height: 40px;
		padding: 0 8px;
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		background: var(--input-bg);
		color: var(--text);
		font: inherit;
		font-size: 12.5px;
		max-width: 320px;
		min-width: 0;
	}
	.drop {
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 8px;
		padding: 28px 16px;
		border: 1.5px dashed var(--border-strong);
		border-radius: var(--radius-lg);
		color: var(--text-muted);
		cursor: pointer;
		text-align: center;
		font-size: 13px;
	}
	.drop.dragging,
	.drop:hover {
		border-color: var(--accent);
		color: var(--text);
	}
	.drop:focus-within {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.drop input {
		position: absolute;
		width: 1px;
		height: 1px;
		opacity: 0;
	}
	.hint {
		font-size: 12px;
		color: var(--text-dim);
		margin: 0;
		display: flex;
		flex-wrap: wrap;
		gap: 6px 12px;
		align-items: center;
	}
	.hint a,
	.link {
		color: var(--accent-link);
		display: inline-flex;
		align-items: center;
		gap: 3px;
	}
	.link {
		all: unset;
		cursor: pointer;
		color: var(--accent-link);
		font-size: 12px;
	}
	.file-line {
		display: flex;
		flex-wrap: wrap;
		gap: 6px 12px;
		align-items: baseline;
		font-size: 13px;
	}
	.dim {
		color: var(--text-dim);
	}
	.small {
		font-size: 12px;
		margin: 0;
	}
	h3 {
		font-size: 13px;
		font-weight: 600;
		margin: 6px 0 0;
	}
	.mapping {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
		gap: 6px 16px;
	}
	.map-row {
		display: grid;
		grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
		gap: 8px;
		align-items: center;
		font-size: 12.5px;
	}
	.col {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		font-family: var(--font-mono);
		font-size: 12px;
	}
	.arrow {
		color: var(--text-faint);
	}
	.options summary {
		cursor: pointer;
		font-size: 12.5px;
		color: var(--accent-link);
		min-height: 32px;
		display: flex;
		align-items: center;
	}
	.grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
		gap: 10px 14px;
		margin: 6px 0;
	}
	.template-save,
	.foot {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		align-items: center;
	}
	.foot {
		justify-content: flex-end;
	}
	.spacer {
		flex: 1;
	}
	.summary {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
	}
	.pill {
		font-size: 12px;
		border: 1px solid var(--border);
		border-radius: 999px;
		padding: 2px 10px;
	}
	.pill-error {
		border-color: var(--danger);
		color: var(--danger);
	}
	.rows-head {
		display: flex;
		justify-content: flex-end;
	}
	.table-wrap {
		overflow-x: auto;
		max-height: 480px;
		overflow-y: auto;
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-md);
	}
	table {
		width: 100%;
		border-collapse: collapse;
		font-size: 12.5px;
	}
	th,
	td {
		text-align: left;
		vertical-align: top;
		padding: 5px 8px;
		border-bottom: 1px solid var(--border-soft);
	}
	th {
		position: sticky;
		top: 0;
		background: var(--surface);
		color: var(--text-dim);
		font-weight: 500;
	}
	.num {
		font-variant-numeric: tabular-nums;
		color: var(--text-dim);
	}
	.r-error td:nth-child(2) {
		color: var(--danger);
		font-weight: 600;
	}
	.err {
		color: var(--danger);
	}
	.warn {
		color: var(--text-muted);
		font-style: italic;
	}
	.chg {
		overflow-wrap: anywhere;
	}
	.error {
		color: var(--danger);
		font-size: 13px;
		margin: 0 0 10px;
	}
</style>
