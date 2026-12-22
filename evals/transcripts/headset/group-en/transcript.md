# Transcript — Q1 planning

Started: 2026-11-19T14:00:00Z

**[00:00:01] Them (Speaker 1):** Okay, I think everyone's here. Thanks for making time. The goal today is to pick what we build next quarter, and I want us to leave with owners.

**[00:00:10] You:** "Sounds good. Do we have the three candidates written down somewhere?"

**[00:00:11] Them (Speaker 1):** Yes, I shared the dock, a flying mode, team workspaces, and csv export for reports. Let me give you the short version of each. A flying mode is the most requested feature in the app store reviews. Team WorkSpaces is what sales keeps asking for, because bigger customers want shared projects. And CSV export is small, but three enterprise customers asked for it this month.

**[00:00:40] Them (Speaker 2):** - From the design side, offline mode is the scariest. Every screen needs a state for when you're offline, and sync conflicts are a whole new set of flows.

**[00:00:50] Them (Speaker 3):** - On engineering it's also the biggest. We'd need a local database on both platforms and a sync protocol. At least two quarters, honestly.

**[00:00:59] Them (Speaker 4):** Workspaces is big too, but it's mostly backend. Permissions, invites, billing per seat.

**[00:01:06] You:** And export is, what, two weeks?

**[00:01:09] Them (Speaker 4):** Two, maybe three with the large reports.

**[00:01:12] Them (Speaker 1):** So realistically we can't do a flying mode and workspaces in the same quarter?

**[00:01:17] Them (Speaker 3):** Not with this team, no.

**[00:01:19] Them (Speaker 2):** Can I make the case for a flying mode for a second? The reviews are brutal. - People use the app on the train and it just... - I know, I read them. - It just shows a spinner. That's what most people complain about.

**[00:01:30] You:** What if we did a lighter version, like caching the last data you saw, read only, no editing offline.

**[00:01:37] Them (Speaker 3):** That's much easier. A read-only cache is maybe three or four weeks.

**[00:01:42] Them (Speaker 2):** I'd take that. It fixes the spinner problem for most people.

**[00:01:45] Them (Speaker 1):** Okay. I like that. Let's think of it as a separate option, then.

**[00:01:50] Them (Speaker 4):** So now it's workspaces. The read-only cache and export?

**[00:01:55] You:** Do all three fit?

**[00:01:57] Them (Speaker 3):** Workspaces is maybe eight weeks with two people. The cache is four weeks with one person. Export is two weeks. On paper, yes, if nobody leaves.

**[00:02:07] Them (Speaker 1):** Which brings us to the staffing thing. Alex, do you want to share?

**[00:02:12] You:** Yeah, Priscilla is leaving at the end of December. She's moving to the platform team, so we lose one backend engineer for the whole quarter.

**[00:02:20] Them (Speaker 4):** Ouch! She knows the bilind code better than anyone.

**[00:02:24] You:** Right, and billing is exactly what Workspaces touches.

**[00:02:27] Them (Speaker 1):** Could we get a contractor to cover for her?

**[00:02:30] You:** I looked into it. Onboarding someone to billing would take a month at least, and there's no approved budget. I don't think it's worth it.

**[00:02:38] Them (Speaker 1):** Okay, agreed. We won't bring in a contractor.

**[00:02:42] Them (Speaker 3):** Could Priscilla do a handover on billing before she leaves?

**[00:02:45] You:** Yes, she offered. I'll set up two knowledge transfer sessions with her before December 11th. And Luis, I'd like you to be in them.

**[00:02:54] Them (Speaker 4):** Sure, happy too.

**[00:02:56] Them (Speaker 2):** So with one person less, what do we drop?

**[00:02:59] Them (Speaker 3):** Without Priscilla, workspaces takes the whole quarter for me and Luis. The cash would have to wait.

**[00:03:05] You:** Let's hold that thought, before we decide. Maya, there's the north wind escalation too, right?

**[00:03:12] Them (Speaker 1):** Yes, Northwind is our biggest customer, and their monthly reports take over a minute to load. Their CTO emailed our CEO on Monday.

**[00:03:21] Them (Speaker 4):** I looked at it yesterday. It's one query doing a full scan on the events table. It's not a big fix. It needs an index and a rewrite of the query.

**[00:03:31] Them (Speaker 1):** How long?

**[00:03:33] Them (Speaker 4):** Two or three days, plus testing on a copy of their data.

**[00:03:37] You:** Then that comes first, before any of the new work starts. Luis, can you own it?

**[00:03:43] Them (Speaker 4):** Yes, I'll have the Northwind fix in production by next Wednesday.

**[00:03:47] Them (Speaker 1):** And I'll email their CTO today to tell them a fix is coming next week.

**[00:03:52] Them (Speaker 2):** Should we also offer them a call?

**[00:03:54] Them (Speaker 1):** Let's see how they react to the email first.

**[00:03:57] You:** Okay, back to the plan. Given everything, here's what I'd propose.

**[00:04:02] Them (Speaker 3):** Wait, before that, one more idea. Someone in sales asked if we could add an AI assistance to the reports.

**[00:04:10] Them (Speaker 1):** Interesting. Let's talk about it with sales some other time. It's not what today is about.

**[00:04:15] You:** so here's the proposal export goes first in the first two weeks because it's small and three customers are waiting then workspaces is the main project for the quarter with way and louise and the read only cash waits until someone is free

**[00:04:30] Them (Speaker 2):** I'm not thrilled about the cache waiting, but I get it.

**[00:04:34] Them (Speaker 3):** One thing, export should come after the Northwind fix, since it's Louise either way.

**[00:04:40] Them (Speaker 4):** Right, I can do export after Northwind, and way starts the workspaces back and in parallel.

**[00:04:46] Them (Speaker 1):** That works. Ok. Let's make it official. Next quarter. CSV export ships first, then team workspaces is the main project, and the read-only offline cache waits until the quarter after.

**[00:05:00] Them (Speaker 2):** okay then i'll have the first workspace designs ready by december 4th so engineering isn't waiting on me and i'll write the technical design for

**[00:05:08] Them (Speaker 3):** workspace permissions i can have a draft by december 1st

**[00:05:13] Them (Speaker 4):** could we review the designs and the take doc in the same session

**[00:05:16] Them (Speaker 1):** it would save one review for both

**[00:05:19] You:** Okay, I think that's everything. Maya, anything else?

**[00:05:24] Them (Speaker 1):** just that i'll send a summary of the plan to leadership tomorrow

**[00:05:27] Them (Speaker 2):** Thanks, everyone.

**[00:05:29] Them (Speaker 3):** Thanks, bye.
