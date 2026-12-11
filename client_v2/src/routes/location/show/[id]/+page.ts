import type { PageLoad } from './$types';

// A location label's QR (see $lib/labels/qr.ts) points at `/location/show/<id>`.
// The id is the location's stable number, so the label still works after the
// location is renamed; the page looks the current name up and opens the spool
// list filtered to it. Not prerenderable (dynamic id).
export const prerender = false;

export const load: PageLoad = ({ params }) => ({ id: Number(params.id) });
