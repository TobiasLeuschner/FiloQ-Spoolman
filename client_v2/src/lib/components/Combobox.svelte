<script lang="ts">
	import { portal } from '$lib/actions/portal';
	import { getFieldLabelId } from './fieldLabel';

	interface Props {
		value: string | number;
		options: string[];
		placeholder?: string;
		mono?: boolean;
		invalid?: boolean;
		/** Announce the field as required. The visible marker is the caller's `*`. */
		required?: boolean;
		disabled?: boolean;
		/** Dashed-underline style (matches EditableField) instead of the bordered
		 *  box style used in forms. */
		underline?: boolean;
		/** Fired on every change — typing or picking an option. */
		oninput?: (value: string) => void;
		/** Accessible name, for use outside a <Field> or <label> that supplies one. */
		ariaLabel?: string;
		maxlength?: number;
		/** Show a chevron so the field reads as a dropdown (only while there are options). */
		chevron?: boolean;
		/** Label of a last entry that takes the typed text as a new value, offered while
		 *  the text matches no option exactly. */
		createLabel?: (text: string) => string;
		/** A display name and a short value (a reading, a count) shown with an option.
		 *  Typing matches the name too. */
		describe?: (option: string) => { title?: string; badge?: string } | undefined;
	}

	let {
		value,
		options,
		placeholder = '',
		mono = false,
		invalid = false,
		required = false,
		disabled = false,
		underline = false,
		oninput,
		ariaLabel,
		maxlength,
		chevron = false,
		createLabel,
		describe
	}: Props = $props();

	// Named by the enclosing <Field>'s label cell when there is one; see fieldLabel.ts.
	const fieldLabelId = getFieldLabelId();
	const listId = $props.id();
	let open = $state(false);
	let highlight = $state(-1);
	let inputEl = $state<HTMLInputElement>();
	let listEl = $state<HTMLUListElement>();
	// Dropdown is portaled to <body> and anchored to the input's rect so it never gets
	// clipped by scrollable/overflow-hidden ancestors (e.g. the modal body). It is
	// position:absolute in page coordinates (rect + scroll offset) rather than fixed in
	// viewport ones: when the iOS keyboard opens, Safari scrolls the page and shifts the
	// visual viewport, and a fixed list was left stranded far above its field.
	let rect = $state({ top: 0, left: 0, width: 0 });

	// True while the user is actively typing, false when the list was just opened
	// with a pre-filled value. On open we show the full list (so all options are
	// visible immediately); once typing starts we always filter by substring —
	// even when the query exactly matches an option (typing "PLA" still narrows
	// to "PLA"/"PLA+" rather than snapping back to the full list).
	let typing = $state(false);
	let filtered = $derived.by(() => {
		const q = String(value).trim().toLowerCase();
		if (!typing || !q) return options;
		return options.filter(
			(o) => o.toLowerCase().includes(q) || (describe?.(o)?.title ?? '').toLowerCase().includes(q)
		);
	});
	// The typed text, offered as a new value when no option is exactly it.
	let createText = $derived.by(() => {
		const q = String(value).trim();
		if (!createLabel || !typing || !q) return '';
		return options.some((o) => o.toLowerCase() === q.toLowerCase()) ? '' : q;
	});
	// Keyboard highlight runs over the options, then the create entry.
	let count = $derived(filtered.length + (createText ? 1 : 0));
	let showChevron = $derived(chevron && options.length > 0);

	function reposition() {
		if (!inputEl) return;
		const r = inputEl.getBoundingClientRect();
		rect = { top: r.bottom + window.scrollY, left: r.left + window.scrollX, width: r.width };
	}

	function openList() {
		if (disabled || (options.length === 0 && !createLabel) || open) return;
		reposition();
		open = true;
		typing = false;
		highlight = -1;
	}
	function close() {
		open = false;
		highlight = -1;
	}
	function choose(opt: string) {
		oninput?.(opt);
		close();
		inputEl?.focus();
	}
	function onBlur(e: FocusEvent) {
		// Tabbing (or otherwise moving focus) away from the input closes the list.
		// Selecting an option keeps focus via choose() → inputEl.focus(); its
		// onpointerdown preventDefault stops the click itself from blurring us.
		// Ignore blurs that hand focus into the list so keyboard nav there is safe.
		const next = e.relatedTarget as Node | null;
		if (next && listEl?.contains(next)) return;
		close();
	}
	function onInput(e: Event & { currentTarget: HTMLInputElement }) {
		oninput?.(e.currentTarget.value);
		if (!open) openList();
		typing = true;
		highlight = -1;
	}
	function onKeydown(e: KeyboardEvent) {
		if (!open) {
			if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
				openList();
				e.preventDefault();
			}
			return;
		}
		if (e.key === 'ArrowDown') {
			highlight = Math.min(highlight + 1, count - 1);
			e.preventDefault();
		} else if (e.key === 'ArrowUp') {
			highlight = Math.max(highlight - 1, 0);
			e.preventDefault();
		} else if (e.key === 'Enter') {
			// Commit: take the highlighted option, or an exact match of what's
			// typed; otherwise just accept the typed free-text value. Either way
			// close the list and swallow the Enter so it doesn't submit a
			// surrounding form while the dropdown is open.
			if (highlight >= 0 && highlight < filtered.length) {
				choose(filtered[highlight]);
			} else if (createText && highlight === filtered.length) {
				choose(createText);
			} else {
				const q = String(value).trim().toLowerCase();
				const exact = filtered.find((o) => o.toLowerCase() === q);
				if (exact) choose(exact);
				else close();
			}
			e.preventDefault();
		} else if (e.key === 'Escape') {
			// Swallow it: an enclosing dialog (AddSpoolModal) closes on any Escape
			// reaching the window, so without this, dismissing the dropdown would
			// also discard the whole form.
			close();
			e.stopPropagation();
		}
	}

	// While open: outside pointer closes it, scroll/resize keeps it anchored.
	$effect(() => {
		if (!open) return;
		const onPointer = (e: PointerEvent) => {
			const t = e.target as Node;
			if (inputEl?.contains(t) || listEl?.contains(t)) return;
			close();
		};
		// The visual viewport moves as the on-screen keyboard opens, often without any
		// window scroll/resize event, so follow it too.
		const vv = window.visualViewport;
		window.addEventListener('pointerdown', onPointer, true);
		window.addEventListener('scroll', reposition, true);
		window.addEventListener('resize', reposition);
		vv?.addEventListener('resize', reposition);
		vv?.addEventListener('scroll', reposition);
		return () => {
			window.removeEventListener('pointerdown', onPointer, true);
			window.removeEventListener('scroll', reposition, true);
			window.removeEventListener('resize', reposition);
			vv?.removeEventListener('resize', reposition);
			vv?.removeEventListener('scroll', reposition);
		};
	});
</script>

{#snippet field()}
	<input
		bind:this={inputEl}
		class="cbx"
		class:mono
		class:underline
		class:invalid
		class:has-chevron={showChevron}
		{value}
		{placeholder}
		{disabled}
		{maxlength}
		role="combobox"
		aria-expanded={open}
		aria-controls={listId}
		aria-label={ariaLabel}
		aria-labelledby={ariaLabel ? undefined : fieldLabelId}
		aria-autocomplete="list"
		aria-invalid={invalid ? 'true' : undefined}
		aria-required={required ? 'true' : undefined}
		autocomplete="off"
		onfocus={openList}
		onclick={openList}
		onblur={onBlur}
		oninput={onInput}
		onkeydown={onKeydown}
	/>
{/snippet}

{#if showChevron}
	<span class="cbx-wrap" class:underline>
		{@render field()}
		<svg class="cbx-chevron" class:open viewBox="0 0 24 24" aria-hidden="true">
			<path d="M6 9l6 6 6-6" />
		</svg>
	</span>
{:else}
	{@render field()}
{/if}
{#if open && count > 0}
	<ul
		bind:this={listEl}
		use:portal
		id={listId}
		role="listbox"
		class="cbx-list"
		style="top:{rect.top}px; left:{rect.left}px; width:{rect.width}px;"
	>
		{#each filtered as opt, i (opt)}
			<li role="option" aria-selected={opt === String(value)}>
				<button
					type="button"
					class="cbx-opt"
					class:hl={i === highlight}
					class:sel={opt === String(value)}
					onpointerdown={(e) => {
						e.preventDefault();
						choose(opt);
					}}
					onmouseenter={() => (highlight = i)}
				>
					{#if describe?.(opt)}
						{@const d = describe(opt)}
						<span class="cbx-row">
							<span class="cbx-text">
								{#if d?.title}<span class="cbx-title">{d.title}</span>{/if}
								<span class={d?.title ? 'cbx-sub' : undefined}>{opt}</span>
							</span>
							{#if d?.badge}<span class="cbx-badge">{d.badge}</span>{/if}
						</span>
					{:else}
						{opt}
					{/if}
				</button>
			</li>
		{/each}
		{#if createText && createLabel}
			<li role="option" aria-selected="false" class="cbx-create-item" class:sep={filtered.length > 0}>
				<button
					type="button"
					class="cbx-opt cbx-create"
					class:hl={highlight === filtered.length}
					onpointerdown={(e) => {
						e.preventDefault();
						choose(createText);
					}}
					onmouseenter={() => (highlight = filtered.length)}
				>
					<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
					{createLabel(createText)}
				</button>
			</li>
		{/if}
	</ul>
{/if}

<style>
	.cbx {
		width: 100%;
		border: 1px solid var(--border-strong);
		background: none;
		border-radius: 7px;
		padding: 9px 12px;
		color: var(--text);
		font-size: 13px;
		/* Matches .form input spacing below its label text. */
		margin-top: 5px;
	}
	.cbx:focus {
		outline: none;
		border-color: var(--accent);
	}
	.cbx.invalid {
		border-color: var(--danger);
	}
	/* Inline dashed-underline variant, matching EditableField. */
	.cbx.underline {
		border: none;
		border-bottom: 1px dashed var(--track);
		border-radius: 0;
		padding: 2px 0;
		font-size: 12.5px;
		margin-top: 0;
	}
	.cbx.underline:focus {
		border-bottom-color: var(--accent);
	}

	.cbx-list {
		position: absolute;
		z-index: 3000;
		margin: 4px 0 0;
		padding: 4px;
		list-style: none;
		max-height: 240px;
		overflow-y: auto;
		background: var(--surface-raised);
		border: 1px solid var(--border-strong);
		border-radius: var(--radius-md);
		box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
	}
	.cbx-opt {
		display: block;
		width: 100%;
		text-align: left;
		background: none;
		border: none;
		padding: 7px 10px;
		border-radius: var(--radius);
		color: var(--text);
		font-size: 13px;
		cursor: pointer;
	}
	/* Chevron variant: the wrapper takes the input's outer spacing. */
	.cbx-wrap {
		position: relative;
		display: block;
		width: 100%;
		margin-top: 5px;
	}
	.cbx-wrap .cbx {
		margin-top: 0;
	}
	.cbx-wrap.underline {
		margin-top: 0;
	}
	.cbx.has-chevron {
		padding-right: 34px;
	}
	.cbx.has-chevron.underline {
		padding-right: 22px;
	}
	.cbx-chevron {
		position: absolute;
		right: 10px;
		top: 50%;
		width: 16px;
		height: 16px;
		margin-top: -8px;
		fill: none;
		stroke: var(--text);
		stroke-width: 2;
		stroke-linecap: round;
		stroke-linejoin: round;
		pointer-events: none;
		transition: transform 0.15s;
	}
	.cbx-wrap.underline .cbx-chevron {
		right: 0;
	}
	.cbx-chevron.open {
		transform: rotate(180deg);
	}
	.cbx-row {
		display: flex;
		align-items: center;
		gap: 10px;
	}
	.cbx-text {
		display: flex;
		flex-direction: column;
		gap: 2px;
		flex-grow: 1;
		min-width: 0;
		overflow-wrap: anywhere;
	}
	.cbx-sub {
		font-family: var(--font-mono);
		font-size: 11.5px;
		color: var(--text-muted);
	}
	.cbx-badge {
		flex-shrink: 0;
		font-size: 12px;
		padding: 2px 8px;
		border-radius: 999px;
		background: var(--accent-wash);
		color: var(--text);
		white-space: nowrap;
	}
	.cbx-create-item.sep {
		border-top: 1px solid var(--border);
		margin-top: 4px;
		padding-top: 4px;
	}
	.cbx-create {
		display: flex;
		align-items: center;
		gap: 8px;
		color: var(--accent);
	}
	.cbx-create svg {
		width: 15px;
		height: 15px;
		flex-shrink: 0;
		fill: none;
		stroke: currentColor;
		stroke-width: 2.2;
		stroke-linecap: round;
	}
	@media (prefers-reduced-motion: reduce) {
		.cbx-chevron {
			transition: none;
		}
	}
	.cbx-opt.hl {
		background: var(--accent-wash);
	}
	.cbx-opt.sel {
		color: var(--accent);
	}

	/* iOS browsers zoom the page when a field under 16px is focused, which also throws the
	   dropdown out of place. Only on touch devices running iOS: -webkit-touch-callout is
	   supported by iOS WebKit alone. */
	@media (pointer: coarse) {
		@supports (-webkit-touch-callout: none) {
			.cbx,
			.cbx.underline {
				font-size: 16px;
			}
		}
	}
</style>
