# 2. Project scope and assumptions

- Status: Accepted
- Date: 2026-12-20

## Context

Field service businesses (HVAC, plumbing, electrical, appliance repair) run their jobs in a field
service management (FSM) system or a CRM. The slowest, least reliable step is usually the job
closeout: after the visit the technician has to type what they did, which parts they used, the
equipment details and whether the customer needs more work. Typed on a phone in a van, these notes
are short, late or missing, and the office chases them by phone before it can invoice.

Technicians will happily talk for thirty seconds and take a photo of the nameplate. Speech-to-text
and image recognition can turn that into the structured fields the FSM needs, but a model's output
cannot be written straight into the system of record: it can mishear a part or invent a serial
number.

The goal is a small but complete sample that shows AI automation, a custom business application,
REST and webhook integrations with a field service system, and an automated workflow, built to a
professional standard. Scope has to stay small enough to finish properly.

## Decision

Build **Truckside**, a service that:

1. Receives assigned work orders from the FSM over a signed webhook.
2. Gives the technician a capture link where they record a voice note and add photos.
3. Transcribes the audio, reads the photos (equipment nameplates, faults, finished work) and drafts
   a structured closeout, then checks the draft against that evidence.
4. Puts every draft in front of a person in the office, who corrects and approves it.
5. Writes the approved closeout back to the FSM over its REST API and emits a signed webhook so a
   workflow tool (n8n, Make, Zapier) can run follow-on steps.

Assumptions:

- **One company, one office.** No multi-tenancy. The office signs in with one shared account; the
  technician is authorised by the capture link alone (ADR to follow with the feature).
- **One closeout per work order.** Return visits are new work orders in the FSM.
- **The FSM is generic.** Real FSM APIs (and their sandboxes) need accounts. Truckside talks to a
  documented REST contract, and the repository ships a small sandbox that implements it. Adapting
  to a specific vendor means writing one client class.
- **A human always approves.** There is no auto-approve mode in 1.0, even for "confident" drafts.
- **English only** for voice notes and drafts.
- **All data is synthetic**: fictional customers, addresses, equipment brands and voice notes made
  with a speech synthesiser.

Out of scope for 1.0: technician accounts and offline-first mobile app, invoicing and pricing,
scheduling, multi-language support, and a vendor-specific FSM integration.

## Consequences

- The project has one clear flow to finish in depth (capture, AI, review, sync) instead of many
  shallow features.
- Human review limits how much time the AI saves; it is the price of never writing an invented
  serial number into a customer's equipment history.
- Integrating a real FSM later is contained to the client class and its webhook payload mapping.
