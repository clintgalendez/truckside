# n8n: react to synced closeouts

`closeout-synced.json` is an n8n workflow that receives Truckside's `closeout.synced` event
(ADR 11) and turns follow-up requests into a task you can send anywhere.

```mermaid
flowchart LR
  A[Webhook<br/>POST /webhook/truckside] --> B[Verify signature]
  B -- valid --> E{Follow-up needed?}
  E -- yes --> F[Shape follow-up task] --> C[Acknowledge 200]
  E -- no --> C
  B -- invalid --> R[Reject 401]
```

| Node | What it does |
| --- | --- |
| Verify signature | Checks `Truckside-Signature` (HMAC-SHA256 over `"<t>.<raw body>"`, five-minute window) with `crypto.timingSafeEqual`, then parses the body. Invalid requests get **401**, which Truckside treats as a permanent failure and shows in the office. |
| Shape follow-up task | A title, details and address for the follow-up, plus `idempotency_key` (the event `id`). Replace it with your CRM, ticketing, email or chat node. |
| Acknowledge | Answers 200 only after the steps before it have succeeded. If any step fails, n8n answers 500 and Truckside retries the delivery with backoff. |

### Repeated events

Truckside delivers at least once: an event can arrive again, for example if n8n finished but its
answer was lost. Make the action idempotent on the event `id`, for example by using
`idempotency_key` as the record's external id in an upsert, or as the API's idempotency key.

The workflow deliberately does not use n8n's Remove Duplicates node for this. In testing it
recorded an event as seen even when a later node failed, so Truckside's retry was dropped as a
duplicate and the follow-up was lost.

## Run it

The workflow needs two settings in n8n's environment, because it reads the shared secret with
`$env` and uses Node's `crypto` module:

```bash
N8N_BLOCK_ENV_ACCESS_IN_NODE=false
NODE_FUNCTION_ALLOW_BUILTIN=crypto
TRUCKSIDE_WEBHOOK_SECRET=<the same value as Truckside's AUTOMATION_WEBHOOK_SECRET>
```

Import and publish it (or use **Import from File** in the editor and publish):

```bash
n8n import:workflow --input=integrations/n8n/closeout-synced.json
n8n publish:workflow --id=trucksideCloseoutSynced
```

Then point Truckside at it:

```bash
AUTOMATION_WEBHOOK_URL=http://<n8n host>:5678/webhook/truckside
AUTOMATION_WEBHOOK_SECRET=<32+ random characters>
```

Allowing `$env` is fine on an n8n instance that only you use. On a shared instance, keep env
access blocked and keep the secret somewhere only this workflow can read.

## How it was checked

Against n8n 3.6.8 in Docker, with events signed by Truckside's own `AutomationWebhook`: a valid
event (including non-ASCII text) produced the follow-up task and a 200; a wrong secret got 401
"Signature does not match"; an unsigned request got 401; and with a copy of the workflow whose
follow-up step fails once, the first delivery got 500 and the retry completed the task.

## Make or Zapier

The same event works with Make's custom webhook or Zapier's Catch Raw Hook. Verify the signature
over the raw body before acting on it, answer only after the work succeeds, and make the action
idempotent on `id`.
