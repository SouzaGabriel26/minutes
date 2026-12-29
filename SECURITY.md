# Security policy

Minutes is a personal, local-first tool maintained on a best-effort basis. Only the latest
commit on `main` is supported.

## Reporting a vulnerability

Please do not open a public issue for a security problem. Report it privately through
GitHub: open the repository's **Security** tab and choose **Report a vulnerability**. Include
what you found, how to reproduce it, and what an attacker could do with it.

If that option isn't available, open an issue that asks for a private contact, without any
details of the problem, and you will get one.

You can expect an acknowledgement within a few days. There is no bug bounty.

## Scope

Things worth reporting include anything that could expose recorded audio, transcripts, notes or
summaries to another user or process, send them off the machine without the user asking, or let
untrusted input (a crafted audio file, transcript or meeting folder) run code.

Recordings, transcripts and notes are stored unencrypted in the app's recordings folder
(`recordings/` in the checkout, or `~/Documents/Minutes` if the app wasn't built with
`frontend/build.sh`). The app keeps that folder readable only by the macOS account that owns it.
Protecting it beyond that (FileVault, backups, who can log in to the Mac) is up to the user.
