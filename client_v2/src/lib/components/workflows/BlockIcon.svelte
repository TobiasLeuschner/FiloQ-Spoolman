<script lang="ts">
	// The icon the catalog names for a block. Only the icons the server uses are bundled; an
	// unknown name gets a neutral one, so a newer server still draws.
	import Archive from '@lucide/svelte/icons/archive';
	import ArchiveRestore from '@lucide/svelte/icons/archive-arrow-up';
	import ArrowRightLeft from '@lucide/svelte/icons/arrow-right-left';
	import Battery from '@lucide/svelte/icons/battery';
	import Bell from '@lucide/svelte/icons/bell';
	import CalendarClock from '@lucide/svelte/icons/calendar-clock';
	import Clock from '@lucide/svelte/icons/clock';
	import Copy from '@lucide/svelte/icons/copy';
	import Flame from '@lucide/svelte/icons/flame';
	import Gauge from '@lucide/svelte/icons/gauge';
	import Globe from '@lucide/svelte/icons/globe';
	import Hand from '@lucide/svelte/icons/hand';
	import Hourglass from '@lucide/svelte/icons/hourglass';
	import ListChecks from '@lucide/svelte/icons/list-checks';
	import ListFilter from '@lucide/svelte/icons/list-filter';
	import MapPin from '@lucide/svelte/icons/map-pin';
	import Nfc from '@lucide/svelte/icons/nfc';
	import Unlink from '@lucide/svelte/icons/unlink';
	import PackageOpen from '@lucide/svelte/icons/package-open';
	import PenLine from '@lucide/svelte/icons/pen-line';
	import Pencil from '@lucide/svelte/icons/pencil';
	import PencilLine from '@lucide/svelte/icons/pencil-line';
	import Play from '@lucide/svelte/icons/play';
	import CirclePlus from '@lucide/svelte/icons/circle-plus';
	import Printer from '@lucide/svelte/icons/printer';
	import Repeat from '@lucide/svelte/icons/repeat';
	import Repeat2 from '@lucide/svelte/icons/repeat-2';
	import Replace from '@lucide/svelte/icons/replace';
	import Scale from '@lucide/svelte/icons/scale';
	import Scan from '@lucide/svelte/icons/scan';
	import ScanSearch from '@lucide/svelte/icons/scan-search';
	import ScrollText from '@lucide/svelte/icons/scroll-text';
	import Search from '@lucide/svelte/icons/search';
	import Split from '@lucide/svelte/icons/split';
	import Square from '@lucide/svelte/icons/square';
	import StickyNote from '@lucide/svelte/icons/sticky-note';
	import Trash from '@lucide/svelte/icons/trash';
	import Variable from '@lucide/svelte/icons/variable';
	import Webhook from '@lucide/svelte/icons/webhook';
	import Workflow from '@lucide/svelte/icons/workflow';
	import Zap from '@lucide/svelte/icons/zap';

	const ICONS = {
		archive: Archive,
		'archive-restore': ArchiveRestore,
		'arrow-right-left': ArrowRightLeft,
		battery: Battery,
		bell: Bell,
		'calendar-clock': CalendarClock,
		clock: Clock,
		copy: Copy,
		flame: Flame,
		gauge: Gauge,
		globe: Globe,
		hand: Hand,
		hourglass: Hourglass,
		'list-checks': ListChecks,
		'list-filter': ListFilter,
		'map-pin': MapPin,
		nfc: Nfc,
		'nfc-off': Unlink,
		'package-open': PackageOpen,
		'pen-line': PenLine,
		pencil: Pencil,
		'pencil-line': PencilLine,
		play: Play,
		'plus-circle': CirclePlus,
		printer: Printer,
		repeat: Repeat,
		'repeat-2': Repeat2,
		replace: Replace,
		scale: Scale,
		scan: Scan,
		'scan-search': ScanSearch,
		'scroll-text': ScrollText,
		search: Search,
		split: Split,
		square: Square,
		'sticky-note': StickyNote,
		trash: Trash,
		variable: Variable,
		webhook: Webhook,
		workflow: Workflow
	} as const;

	let { name, size = 16 }: { name: string | null | undefined; size?: number } = $props();
	let Icon = $derived(ICONS[(name ?? '') as keyof typeof ICONS] ?? Zap);
</script>

<Icon {size} aria-hidden="true" />
