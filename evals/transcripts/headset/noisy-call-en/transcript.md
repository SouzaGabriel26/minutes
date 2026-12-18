# Transcript — Nightly import failures: escalation call

Started: 2026-11-24T14:00:00Z

**[00:00:01] You:** Hi everyone. Thanks for jumping on so early. Gus, Laina, can you hear us okay?

**[00:00:07] Them (Speaker 1):** Mostly. We're in the warehouse office, so sorry about the forklifts in the background.

**[00:00:13] Them (Speaker 2):** Yeah, it's really loud here today. Go ahead.

**[00:00:16] You:** No problem. Devon from our support team is on the call too. So the nightly import failed again last night?

**[00:00:23] Them (Speaker 3):** Hi all, yes, I've got the logs open. That's the fourth failure in a row.

**[00:00:28] Them (Speaker 1):** Fourth one this week. Our morning pick lists were empty again, and the floor started an hour late.

**[00:00:35] You:** Sorry, Gus. You cut out there. The floor started how late?

**[00:00:39] Them (Speaker 1):** An hour. One full hour late. We had about 14 people standing around.

**[00:00:42] Them (Speaker 2):** And I had to rebuild the lists by hand from the spreadsheet export.

**[00:00:46] Them (Speaker 3):** Okay, so here's what I see. The import time's out after 30 minutes, and your file last night was much bigger than usual.

**[00:00:55] Them (Speaker 2):** How big? We didn't change anything on our side.

**[00:00:59] Them (Speaker 3):** 2.4 gigabytes. It's normally around 800 megabytes.

**[00:01:01] Them (Speaker 2):** Wait, take it again? 2 point what?

**[00:01:05] Them (Speaker 3):** 2.4 gigabytes. Roughly three times the usual size.

**[00:01:09] Them (Speaker 2):** Oh, that's the new holiday catalogue. We added about 12,000 items on Friday.

**[00:01:15] You:** that would explain it, the timeout was set for the old volume

**[00:01:19] Them (Speaker 1):** So can you just raise the time out tonight? I mean, we can't lose another morning.

**[00:01:25] Them (Speaker 3):** I can raise it to two hours for your account today, as a workaround. That should cover a file this size.

**[00:01:32] You:** Let's do that. Devin raises the import timeout to two hours today, so tonight's run goes through.

**[00:01:38] Them (Speaker 2):** Sorry, you broke up there. Two hours, starting tonight.

**[00:01:42] You:** Yes, two hours, starting with tonight's run.

**[00:01:46] Them (Speaker 1):** Good. But that's a patch, right? The catalogue is only going to grow.

**[00:01:51] Them (Speaker 3):** Right. The real fix is to import in batches instead of one big file. Our engineers already have that change in review. They're aiming for next Tuesday. I'll confirm the date with them and email you by Thursday.

**[00:02:05] You:** and i'd like to see the new data before then lena could you send us a sample of the new catalog rose

**[00:02:11] Them (Speaker 2):** Sure. I'll upload a sample of 500 rows to the shared folder this afternoon.

**[00:02:16] Them (Speaker 1):** Should we also split the file on our end? We could send the catalog separately from the orders.

**[00:02:22] Them (Speaker 3):** That would help, but I'd rather not change two things at once.

**[00:02:26] You:** Agreed. We keep your file as it is for now and only change the timeout. If tonight works, we leave it alone until the batch import ships.

**[00:02:34] Them (Speaker 1):** Okay, fine by me. What if it fails again tonight, though?

**[00:02:39] Them (Speaker 3):** The alert goes to our on-call engineer. I'll add your phone number, Gus, so you get a text if it fails. 555-0142. Got it.

**[00:02:52] You:** Let's also put a follow-up on the calendar, Thursday at 10, to check how the next two nights went.

**[00:02:58] Them (Speaker 1):** Me too, sorry. Thursday at 10 or at 2, it's loud in here.

**[00:03:03] You:** 10.10 in the morning. I'll send the invite right after this call.

**[00:03:08] Them (Speaker 1):** Great, thanks for moving fast on this.

**[00:03:11] You:** Of course. Talk to you on Thursday.
