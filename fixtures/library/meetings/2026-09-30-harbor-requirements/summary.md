# Harbor Foods requirements call

## TL;DR
Harbor Foods described its operation (three depots, 45 drivers, about 1,200 deliveries a day) and its requirements: a webhook on every status change, a nightly CSV after the pilot, messages in English and Spanish, and no driver full names shown to customers. Location history is kept for at most 30 days.

## My highlights

### Size of the operation
Harbor Foods has three depots (Newark, Trenton and Camden), 45 drivers and about 1,200 deliveries on a normal day, with the peak in the morning.

### Webhook
Tom needs a webhook whenever a delivery is dispatched, arriving or delivered. Polling the API is not acceptable to him.

### Driver privacy
Customers must not see a driver's full name, because of an incident last year. Priya will confirm what may be shown; until then, no name.

### Location history
The union agreement limits driver location history to 30 days, after which it must be deleted.

## Other topics discussed
- Tom needs a nightly CSV export of the day's deliveries for finance, loaded at 2 a.m.; it can come after the pilot.
- Customer messages must go out in English and Spanish; about a third of the customers prefer Spanish.
- Drivers use company Android phones, some five years old, and battery is already a complaint.
- Weekly syncs with Harbor Foods will be on Thursdays, starting in two weeks.

## Action items
- [ ] Me — Send Tom a draft of the webhook payload (by Friday)
- [ ] Tom Becker — Send the warehouse upgrade dates once the vendor confirms
- [ ] Priya Nair — Confirm what customers may see about the driver
