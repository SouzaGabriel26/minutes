# Transcript — Mobile team daily

Started: 2026-11-17T14:00:00Z

**[00:00:01] Them (Speaker 1):** Morning everyone, let's go quickly, we've got the release on Thursday, Priya, want to start?

**[00:00:08] Them (Speaker 2):** Sure, yesterday I finished the new onboarding screens on Android, today I'm fixing the crash on the settings page, no blockers, except CI, which failed on me three times yesterday.

**[00:00:20] Them (Speaker 3):** Same here, the pipeline keeps timing out on the integration tests.

**[00:00:25] Them (Speaker 1):** Okay, let's come back to see at the end. Marcus, your update?

**[00:00:30] Them (Speaker 3):** Yesterday I shipped the new endpoint for push preferences to staging. Today I'm looking at the rate-limiting bug support reported. I'll have a fix-up for review by tomorrow.

**[00:00:40] Them (Speaker 1):** Great. Sam?

**[00:00:42] You:** I wrapped up the iOS side of onboarding. Today I'm on the dark mode issues in the checkout flow. I'm a bit blocked, though. Because I need the final icons from design.

**[00:00:52] Them (Speaker 1):** Did you ask Lucas?

**[00:00:54] You:** I pinged him yesterday, but no answer yet.

**[00:00:57] Them (Speaker 1):** I'll talk to Lucas this morning and get you the icons today.

**[00:01:01] You:** Thanks. That would help a lot.

**[00:01:04] Them (Speaker 1):** Alright, see, how bad is it?

**[00:01:07] Them (Speaker 2):** Bad enough that people just rerun jobs until they pass. It's maybe one in three runs.

**[00:01:13] Them (Speaker 3):** I think it's the integration tests sharing one database. When two jobs run at the same time, they step on each other.

**[00:01:20] You:** Could we just bump the timeout?

**[00:01:22] Them (Speaker 3):** We tried that last month. It only hid the problem.

**[00:01:26] Them (Speaker 1):** Right. And we can't ship on Thursday with a pipeline we don't trust.

**[00:01:30] Them (Speaker 2):** What about putting the flaky tests aside for a while?

**[00:01:34] Them (Speaker 3):** I'd rather not. Half of them cover payments.

**[00:01:37] Them (Speaker 1):** Agreed. We keep them. Here's the plan. Until the release, integration tests run one job at a time.

**[00:01:45] Them (Speaker 3):** That'll make the pipeline slower, but fine. I'll change the CI config right after stand up.

**[00:01:51] Them (Speaker 1):** And after the release, someone needs to give each job its own database.

**[00:01:56] You:** i can take that i did something similar at my last job i'll write up a proposal by monday

**[00:02:02] Them (Speaker 1):** Perfect. Anything else before we wrap up?

**[00:02:05] Them (Speaker 2):** Just a heads up. I'm out Friday afternoon.

**[00:02:08] Them (Speaker 1):** Noted. Thanks, everyone.
