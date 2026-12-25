# Workflows

A workflow does something by itself when something happens. For example: "when a spool gets an NFC
tag, set *First used* to now, and set my own field *Opened at* if it is still empty."

A workflow is made of:

* **Triggers**: what starts it. A spool change, an NFC tag, a time, a webhook, a click.
* **Conditions** (optional): when it should run. If they do not hold, the *otherwise* steps run
  instead (if there are any).
* **Steps**: what it does. Set fields, note something, book consumption, send a notification,
  call another system, wait, repeat, call another workflow.

The server runs workflows, and only the server. The web client and the FiloQ app show and edit them.
So it does not matter how many devices are connected, which one made a change, or whether the app
is open: every workflow runs exactly once per event.

Only administrators create and change workflows, credentials and webhooks. Everyone who can read
sees the workflows and their history. Running a workflow by hand needs edit rights.

API keys cannot change workflows, unless an administrator allows it for one of their keys with the
manage level: *May edit workflows* on the key in *Account → API keys*. Such a key creates and
changes workflows and nothing else of an administrator's; credentials and webhooks still need a
signed-in administrator. The FiloQ app turns this on for the key it creates when an administrator
connects it; a key made by hand goes without it.

## In the web client

*Workflows* in the top bar lists all workflows: switch them on and off, run them by hand, duplicate,
export or delete them, and start new ones from scratch, from a template or from an exported file.
The tabs next to it show the history of all runs and, for administrators, the webhooks and the
credentials.

The editor has the parts of a workflow one below the other: *When* (the triggers), *Only if* (the
conditions), *Then* (the steps) and *Otherwise*. Each step has its own settings, an optional
condition of its own, and what happens when it fails; *If*, *For each* and *Repeat* hold steps of
their own. The `{}` button next to a text field lists the variables available at that place,
including the results of earlier steps. The server checks the workflow while you build it and marks
the parts that are wrong; a workflow with errors can be saved but not switched on. *Test* runs it on
a spool you choose (see [Testing and the history](#testing-and-the-history)), *Runs* shows its
history. If someone else saved the workflow while you were editing it, saving asks before it
overwrites their version.

A switched-on workflow with a *Run by hand* trigger for spools (or filaments, manufacturers) also
appears as a button on each spool (filament, manufacturer): it runs the workflow for that one.


| Trigger | Fires when |
| --- | --- |
| Spool created, changed, deleted, archived, restored | That happened. *Changed* ignores consumption unless you tick *Include weight changes*. |
| First use, used up | *First used* was set for the first time; the remaining weight reached zero (or almost: below 0.05 g). |
| Weight changed, consumption booked | Any change of the remaining weight; consumption booked by a printer or a person. |
| Threshold crossed | A value goes past a threshold, once: 120 g → 90 g crosses 100 g, 90 g → 80 g does not fire again. It fires again only after the value went back over the threshold. |
| Location changed, note changed, dried | That field changed. *Location changed* can be limited to a *from* and *to* location. |
| Spool field changed | Any field, also one of your own, with *changed*, *set for the first time*, *cleared*, or from/to values. |
| NFC tag added, removed, replaced, moved, any tag change | A tag was linked to or unlinked from a spool. *Replaced*: a spool got a new tag within five minutes of losing one. *Moved*: a tag went from one spool to another. *Added* can be limited to the spool's first tag. |
| NFC tag scanned, unknown tag scanned | A reader or the FiloQ app scanned a known or an unknown tag. A tag lying on a reader counts once, not on every read. Scanning never links anything. |
| NFC tag written | The FiloQ app wrote a tag for a spool. |
| Filament / vendor created, changed, deleted, field changed | As for spools. Presets for material, vendor, colour and price. |
| At a time | Daily, on weekdays, monthly (also the last day of the month), once on a date, or every few minutes or hours. Optionally once for each matching spool or filament. |
| Relative to a date field | For each spool or filament: before, on or after one of its dates, e.g. 30 days after *Opened at*. Once per date; changing the date arms it again. Can repeat (every 7 days). |
| Webhook received | Another system called one of this server's webhook URLs. |
| Run by hand | From the workflow list, the menu of a spool, filament or vendor, or `POST /api/v1/workflow/{id}/run`. |
| Called by another workflow | A *Run workflow* step called it. |

Every event trigger can be limited to sources (only changes from the app, from Moonraker, …) and
can run later: "30 days after a tag was added".

Times are in the server's time zone (*Notifications → Server → Time zone*), summer time included.

## Conditions

Conditions compare a value with a value, a field or an expression: equals, empty, changed,
set for the first time, greater than, between, crossed below, contains, starts with, in a list,
before/after a date, today, older than 30 days, within the next 7 days, true/false, and a free
expression. They can be grouped with AND / OR and negated.

*Changed*, *set for the first time* and *crossed below* compare with the value before the event.

A single step can have its own condition too: then only that step is skipped.

## Steps

| Step | |
| --- | --- |
| Set field (spool, filament, vendor) | Set, copy, calculate or clear any writable field, also your own fields. Values: now, today, the time of the event, a fixed value, another field, an expression; dates plus or minus a time ("+ 6 months"). |
| Set location, change note, book weight, archive | As in the spool form. Notes can be appended, prepended, replaced, or added to the spool's history. Weight: consumption, a weighing (gross), or a remaining weight. |
| NFC tag (spool, filament) | Link a tag, unlink one, or unlink all. The UID can come from the event: `{{event.uid}}`. If the tag already belongs to another spool or filament, the step fails, moves the tag, or leaves it there. |
| Record drying | Sets *Last dried* to now when the app's drying field exists, and adds a drying to the spool's history otherwise. |
| Create (spool, filament, vendor), duplicate spool | Add a record from fixed values or values of the run: a new spool of `filament.id`, a filament of a vendor. *Duplicate spool* adds full copies without the tags (up to 50). Their IDs are in the step's results; *Continue with it* makes later steps work on the new record. A spool's filament can be changed with *Set field* → *Filament*. |
| Delete (spool, filament, vendor) | Deletes the record for good; there is no undo. A filament with spools cannot be deleted. Later steps no longer find it. |
| Load spool, find spools | Work on another spool (by ID or NFC tag), or find all spools matching a condition. |
| Notification | Appears in the notification center, the web client and the app, and goes to the channels you choose. |
| HTTP request | Calls another system. See [HTTP requests](#http-requests). |
| If / otherwise, for each, repeat | For each found spool, each item of a list, or a number of times (at most 500). |
| Set variable | Keep a value for later steps: `variables.name`. |
| Wait | Continue later (minutes to weeks). The run is stored and continues after a restart. |
| Run workflow, stop | Call another workflow; end the run, successfully or with an error. |
| Log | Write a line into the run's log. |

### Overwrite protection

Every *Set field* step says when it may write:

| Option | |
| --- | --- |
| Always | Overwrite whatever is there. |
| Only if empty | Keep an existing value. The default for dates like *First used* or *Opened at*. |
| Only if it has a value | Change only what is already set. |
| Only if different | Write only a changed value. |

The check happens at the moment of writing, so a value someone entered in the meantime is kept.
Writing the value a field already has is never a change, so it starts no other workflow.

### If a step fails

Each step says what happens then: stop the workflow (default), log it and continue, or run its
own alternative steps. A run whose steps partly failed is *partially successful*.

## Variables

Everything a step can use is a variable, written `{{...}}` in texts, without braces in
expressions:

| Variable | |
| --- | --- |
| `spool.*`, `filament.*`, `vendor.*` | The record the run is about: `spool.remaining_weight`, `spool.location`, `spool.extra.opened_at`, `filament.material`, `vendor.name`. Your own fields are under `extra`. |
| `event.*` | What happened: `event.type`, `event.timestamp`, `event.source`, `event.field`, `event.old_value`, `event.new_value`, `event.changes`, `event.before.spool.*`, `event.uid` (NFC), `event.reader`. |
| `webhook.body`, `webhook.query`, `webhook.headers` | What a webhook call sent. |
| `steps.<id>.*` | Results of earlier steps: `steps.h1.status`, `steps.h1.body.id`, `steps.f1.count`. |
| `variables.*` | Values set with *Set variable*. |
| `item`, `index` | The current item in *For each*. |
| `now`, `date`, `time`, `timezone`, `workflow.name` | |

A text that is exactly one placeholder keeps its type: `"{{spool.remaining_weight}}"` in a JSON
body sends a number, not a string. Missing values are empty; the run log says which were missing.

Expressions know `+ - * / %`, comparisons, `&& || !`, and functions such as `round`, `min`,
`max`, `concat`, `upper`, `replace`, `join`, `pluck`, `now()`, `add(date, 6, 'months')`,
`days_between(a, b)`, `format_date(date, '%d.%m.%Y')`, `coalesce(a, b)`, `if(c, a, b)` and
`json_get`. The editor lists all of them. Expressions cannot do anything else: there is no code,
no file or network access, and every result has size limits.

## Your own fields

Workflows can read and write every field you created (*Settings → Extra fields*). FiloQ has no
built-in *Opened at*: create a date field with that name and choose it in the workflow. Templates
that need such a field ask which one to use.

If a field is deleted or changes its type, the workflows using it are marked in the list and the
step says what is wrong; a run that reaches it fails with that message. Switching a workflow on is
refused while it has errors.

## Never twice, never in a loop, never into the past

* **Once per event.** Every run is identified by its event (or its moment in time) and its
  workflow. The database refuses a second run with the same identity: a repeated delivery, two
  devices reporting the same scan, or a restart in the middle does not run anything twice.
* **One change, one run.** Saving a spool with five changed fields is one event.
* **No loops.** A change made by a workflow remembers which workflows caused it. By default,
  workflows do not react to changes made by workflows at all. With *React to changes by
  workflows* switched on, a workflow still never reacts to a chain it is part of, and chains end
  after five workflows. Skipped runs say why in the history.
* **Not retroactive.** Switching a workflow on only reacts to what happens from then on. A date
  that was already due is not made up; missed times while the server was down are made up once.
* **No half runs repeated.** A run that was executing when the server stopped is marked as
  cancelled, not started again: its steps may already have had effects.

Further options per workflow: a cooldown (at most once per N seconds per record), a maximum
duration, a notification when it fails, and whether bulk changes and imports count.

## HTTP requests

An HTTP step calls another system: method, URL, query, headers, body (JSON, form or text) and
timeout, all with variables. The answer is available to later steps: `steps.<id>.status`,
`steps.<id>.body`, `steps.<id>.headers`.

* **Credentials** are stored separately (*Workflows → Credentials*), encrypted, and never shown
  again: basic auth, bearer token, API key (header or query) or custom headers. Each set lists the
  hosts it may be sent to; it is never sent anywhere else, also not after a redirect. Logs and the
  history mask them.
* **Addresses** in your network are allowed; the server itself (localhost) and link-local
  addresses are not. Plain `http://` is allowed with a warning.
* **Retries** on network errors and 5xx answers, with growing delays, only for safe methods unless
  you allow them for others. An idempotency key can be sent along.
* Redirects are followed only when allowed, only to the same host, at most three.
* Answers are read up to 256 KB.
* *Try request* in the editor shows what would be sent, and can send it.

## Webhooks

*Workflows → Webhooks* creates an address other systems can call:

```http
POST /api/v1/workflow/hook/3f9c2a…
X-Webhook-Token: <token>
Content-Type: application/json

{"spool": 12, "grams": 734}
```

The token is shown once and stored as a hash; send it as `X-Webhook-Token`, as a bearer token, or
as `?token=`. Each webhook has a rate limit (default 60 calls a minute). The last call is kept as a
sample, so the editor can offer its fields as variables. A *Webhook received* trigger can take the
spool from the payload (`webhook.body.spool`).

## Testing and the history

* **Simulate** runs a workflow against copies of the data: on a chosen spool, with values you
  enter instead of the stored ones, and with answers you give for HTTP steps. It shows each
  step, the values before and after, and why a step was skipped. Nothing is changed and nothing
  is sent.
* **History**: every run with its trigger, the record, the status (successful, partially
  successful, skipped, failed, waiting, cancelled), the duration and a log of every step. Kept
  for 30 days (setting `workflow_execution_retention_days`, 0 keeps it).

## Templates, export and import

Templates for common cases: tag added → first used / opened at, a reminder after opening, running
low, used up → archive, location changes in the history, weekly stock report. Workflows can be
saved as templates of your own.

Export writes workflows to a JSON file; import creates them switched off. Credentials are never
exported; an import connects to credentials and webhooks of the same name.

