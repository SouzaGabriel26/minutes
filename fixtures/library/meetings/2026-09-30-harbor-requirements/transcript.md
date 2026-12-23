# Transcript — Harbor Foods requirements call

Started: 2026-10-01T00:30:00Z

**[00:00:00] Them (Speaker 1):** Hi Priya, hi Tom. Thanks for doing this so late. Helena is our backend engineer, she'll have most of the questions tonight.

**[00:00:10] Them (Speaker 2):** No problem, evenings are when the warehouse is quiet. I'm Priya, I run delivery operations at Harbor Foods. Tom looks after our systems.

**[00:00:20] Them (Speaker 3):** Hey. I keep the ERP alive, basically.

**[00:00:24] You:** Nice to meet you both. Could you start with the size of the operation, so I know what to design for?

**[00:00:33] Them (Speaker 2):** Sure. Three depots: Newark, Trenton and Camden. Forty-five drivers, and about twelve hundred deliveries on a normal day.

**[00:00:41] Them (Speaker 2):** Mornings are the peak. Most restaurants want everything before eleven.

**[00:00:46] You:** And what phones do the drivers carry?

**[00:00:50] Them (Speaker 2):** Company phones, all Android, and honestly some of them are five years old. Battery is already a complaint.

**[00:00:58] You:** Good to know. When a delivery changes status, do your systems need to hear about it?

**[00:01:05] Them (Speaker 3):** Yes, and that's my big one. I want a webhook every time a delivery is dispatched, arriving or delivered. Polling your API every minute is not going to fly on our side.

**[00:01:19] You:** A webhook is fine. I'll send you a draft of the payload to look at.

**[00:01:26] Them (Speaker 3):** Great. I also need a nightly export, a plain CSV with every delivery of the day. Finance loads it at two in the morning.

**[00:01:37] Them (Speaker 1):** Let's note the CSV, but I don't want to promise it for the pilot.

**[00:01:44] Them (Speaker 3):** It can come after the pilot, as long as it comes.

**[00:01:49] Them (Speaker 2):** Now, something important for me. Customers must not see the driver's full name. We had an incident last year where a customer looked a driver up online.

**[00:02:01] You:** What would be acceptable? A first name, or nothing at all?

**[00:02:06] Them (Speaker 2):** Let me think about it. For now assume no name, and I'll confirm.

**[00:02:12] You:** How long should we keep the location history? We left that open on our side.

**[00:02:19] Them (Speaker 2):** Our union agreement says thirty days at most. After that, driver locations have to be deleted.

**[00:02:26] Them (Speaker 1):** That settles it, then. Thirty days.

**[00:02:29] Them (Speaker 2):** And the messages to customers, they need to be in English and Spanish. About a third of our customers prefer Spanish.

**[00:02:38] Them (Speaker 1):** Makes sense. We'll do both languages.

**[00:02:41] Them (Speaker 2):** Are we still on for October nineteenth?

**[00:02:45] Them (Speaker 1):** That's the target. We'll know for sure after we plan the sprint next week.

**[00:02:52] Them (Speaker 3):** Just don't land it in the middle of my warehouse system upgrade. I don't have the dates yet, but it's coming this fall.

**[00:03:02] Them (Speaker 1):** Please send them to me as soon as you know.

**[00:03:07] Them (Speaker 3):** Will do. I'll send you the upgrade dates when the vendor confirms.

**[00:03:13] You:** And I'll send the webhook draft by Friday.

**[00:03:17] Them (Speaker 2):** Perfect. Let's do a weekly sync, Thursdays work for me.

**[00:03:22] Them (Speaker 1):** Thursdays it is, starting in two weeks.
